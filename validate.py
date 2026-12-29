#!/usr/bin/env python3
"""Check whether SWE-Bench Pro V2 tasks work on community ARM64 images built for V1.

For each task: pull the ARM image, remove later commits from its git history, then run V2's own
tests with the reference patch (must pass) and with no patch (must fail), several times each.
Needs Docker, git and Python 3.8+ on an ARM64 Linux host. No Python packages.

  python3 validate.py --self-test    check the script's own logic, no Docker needed
  python3 validate.py --dry-run      show the chosen tasks
  python3 validate.py                test the tasks (safe to stop and restart)
"""
V2_REPO, V2_COMMIT = "https://github.com/scaleapi/SWE-bench_Pro-os", "66f92766bba642462d4bbe5479e83f91f9211862"
ARM_REPO, ARM_COMMIT = "https://github.com/bdqnghi/swe_benchmark_arm", "b2834f1b0cf94294f409e93c7dccc398b0a2699b"
ARM_IMAGES = "bdqnghi/sweap-images"

import argparse, collections, json, platform, random, re, shutil, subprocess, sys, tempfile, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Prints: HEAD, number of commits that are not ancestors of HEAD, and whether the real fix is present.
PROBE = r"""
cd "${REPO_DIR:-/app}" 2>/dev/null || cd /testbed || exit 1
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*' GIT_NO_LAZY_FETCH=1
git rev-parse HEAD || exit 1
all=$(git cat-file --batch-all-objects --batch-check='%(objecttype)' | grep -c '^commit$')
echo $((all - $(git rev-list --count HEAD)))
git cat-file -e "$FIX^{commit}" 2>/dev/null && echo leaked || echo absent
"""


def sh(*cmd, timeout=None, check=True):
    p = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if check and p.returncode:
        raise RuntimeError("%s failed (%d): %s" % (" ".join(map(str, cmd[:4])), p.returncode, p.stdout[-1500:]))
    return p


def repo_at(url, commit, path):
    if not (path / ".git").exists():
        sh("git", "clone", "-q", "--filter=blob:none", "--no-checkout", url, path, timeout=900)
    sh("git", "-C", path, "cat-file", "-e", commit + "^{commit}")
    return path


def fix_commit(iid):
    """The task name holds the hash of the commit that fixed the issue."""
    return re.match(r"instance_.+?-([0-9a-f]{40})(-v.*)?$", iid).group(1)


def project(iid):
    return re.match(r"instance_(.+?)-[0-9a-f]{40}", iid).group(1)


def choose(ids, per_project, seed):
    groups = collections.defaultdict(list)
    for i in sorted(ids):
        groups[project(i)].append(i)
    # tutanota has only 4 V2 tasks, so it is skipped
    return [i for name in sorted(groups) if len(groups[name]) >= 10
            for i in random.Random("%s-%s" % (seed, name)).sample(groups[name], min(per_project, len(groups[name])))]


def orders(ids, seed, skip=()):
    """One fixed random order per project. A larger --valid later continues it, so the first batch stays the same."""
    groups = collections.defaultdict(list)
    for i in sorted(ids):
        groups[project(i)].append(i)
    # skipped tasks are taken out after shuffling, so adding one does not change the order of the others
    return [[i for i in random.Random("%s-%s" % (seed, name)).sample(g, len(g)) if i not in skip]
            for name, g in sorted(groups.items()) if len(g) >= 10]


def known_unstable():
    return {line.split()[0] for line in (HERE / "known_unstable.txt").read_text(encoding="utf-8").splitlines() if line and line[0] != "#"}


def fill(order, want, run):
    """Test tasks in order until `want` are valid."""
    done = []
    for i in order:
        if sum(t["verdict"] == "valid" for t in done) >= want:
            break
        done.append(run(i))
    return done


def verdict(t):
    """Return 'valid', or the first reason why the task cannot be used."""
    if t.get("error"):
        return "setup error"
    if t["arch"] != "arm64":
        return "not an ARM image"
    if t["head"] != t["base_commit"]:
        return "wrong starting commit"
    if t["after"]["extra_commits"] or t["after"]["fix"] != "absent":
        return "history not clean"
    gold, empty = t["runs"]["gold"], t["runs"]["empty"]
    if not gold or not empty or "error" in gold + empty:
        return "run error"
    if len(set(gold)) > 1 or len(set(empty)) > 1:
        return "unstable"
    if gold[0] != "pass":
        return "needs internet" if t.get("offline_error") else "reference patch fails"
    if empty[0] != "fail":
        return "empty patch passes"
    return "valid"


def probe(image, iid):
    p = sh("docker", "run", "--rm", "--network=none", "--entrypoint", "bash", "-e", "FIX=" + fix_commit(iid),
           image, "-c", PROBE, timeout=600)
    head, extra, fix = p.stdout.split()[-3:]
    return {"head": head, "extra_commits": int(extra), "fix": fix}


def fix_tests(test_patch, fix):
    """Replace one file's part of V2's test patch with a corrected version of that part."""
    parts = re.split(r"^(?=diff --git )", test_patch, flags=re.M)
    same = [n for n, part in enumerate(parts) if part.split("\n", 1)[0] == fix.split("\n", 1)[0]]
    if len(same) != 1:
        raise ValueError("the fix does not match V2's test patch")
    parts[same[0]] = fix.rstrip("\n") + "\n"
    return "".join(parts)


def tests_for(iid, task_dir, out, official):
    """V2's own tests, or a copy with our fix from test_fixes/ if the task has one."""
    fix = HERE / "test_fixes" / (iid + ".diff")
    if official or not fix.exists():
        return task_dir / "tests", False
    fixed = out / iid / "fixed" / "tests"
    shutil.copytree(str(task_dir / "tests"), str(fixed), dirs_exist_ok=True)
    patch = fixed / "test_patch.patch"
    patch.write_text(fix_tests((task_dir / "tests" / "test_patch.patch").read_text(encoding="utf-8"), fix.read_text(encoding="utf-8")), encoding="utf-8")
    return fixed, True


def run_once(image, task_dir, tests, mode, out, limits):
    """One fresh container. Returns pass, fail or error."""
    saved = out / "result.txt"
    if saved.exists() and saved.read_text() in ("pass", "fail"):
        return saved.read_text()
    out.mkdir(parents=True, exist_ok=True)
    for old in ("output.json", "reward.txt"):  # left over from an interrupted run
        if (out / old).exists():
            (out / old).unlink()
    name, start, result, log = "armtrial-" + uuid.uuid4().hex[:12], time.time(), "error", ""
    try:
        sh("docker", "run", "-d", "--init", "--name", name, "--platform", "linux/arm64", "--cpus", limits["cpus"],
           "--memory", "%dm" % limits["memory_mb"], "--network", "armtrial-sandbox", "--pids-limit", "4096", "--ulimit", "nofile=65536:65536",
           "--entrypoint", "sleep", image, "infinity", timeout=120)
        sh("docker", "exec", name, "mkdir", "-p", "/logs/verifier")
        if mode == "gold":
            sh("docker", "cp", task_dir / "solution", name + ":/solution")
            log += sh("docker", "exec", name, "bash", "/solution/solve.sh", timeout=300).stdout
        sh("docker", "cp", tests, name + ":/tests")
        log += sh("docker", "exec", name, "bash", "/tests/test.sh", timeout=limits["timeout"], check=False).stdout
        sh("docker", "cp", name + ":/logs/verifier/.", out)
        # Without output.json the tests never ran, so a 0 would not be a real "fail".
        if (out / "output.json").exists():
            result = {"1": "pass", "0": "fail"}.get((out / "reward.txt").read_text().strip(), "error")
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
        log += "\nERROR: %s" % e
    finally:
        sh("docker", "rm", "-f", name, check=False)
        (out / "log.txt").write_text(log, encoding="utf-8")
        (out / "seconds.txt").write_text(str(round(time.time() - start)))
        saved.write_text(result)
    return result


# Compile the untouched project once, so each test only compiles what a patch changes. Hidden tests are not in the
# container yet, so nothing about them can end up in the cache. Go only; a partial cache is fine, a changed file is not.
WARM = r"""
cd /app 2>/dev/null || cd /testbed || exit 1
export PATH=$PATH:/usr/local/go/bin GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'
[ -f go.mod ] && command -v go >/dev/null || exit 0
before=$(git status --porcelain)
timeout 1800 go test -run '^$' ./... >/dev/null 2>&1
git checkout -q HEAD -- go.work.sum go.sum 2>/dev/null; git checkout -q HEAD -- go.sum 2>/dev/null  # go may add lines
[ "$(git status --porcelain)" = "$before" ] || { echo "warming changed the project files"; exit 1; }
"""


def clean_image(source, clean, warm):
    """Clean the git history in a container and save it. Not `docker build`: its cache would keep the disk space in use."""
    name = "armtrial-" + uuid.uuid4().hex[:12]
    try:
        sh("docker", "run", "-d", "--init", "--name", name, "--platform", "linux/arm64", "--network=none", "--user", "root", "--cpus", "2",
           "--entrypoint", "sleep", source, "infinity", timeout=300)
        sh("docker", "cp", HERE / "clean_history.sh", name + ":/tmp/clean_history.sh")
        sh("docker", "exec", name, "bash", "-c", "bash /tmp/clean_history.sh && rm /tmp/clean_history.sh", timeout=3600)
        if warm:
            sh("docker", "exec", name, "bash", "-c", WARM, timeout=2000)
        sh("docker", "commit", "--change", "USER root", name, clean, timeout=1800)
    finally:
        sh("docker", "rm", "-f", name, check=False)


def run_task(iid, info, task_dir, out, repeats, rolling=False, warm=False, official=False):
    t = {"id": iid, "project": project(iid), "base_commit": info["base_commit"], "runs": {"gold": [], "empty": []}}
    try:
        toml = (task_dir / "task.toml").read_text(encoding="utf-8")
        limits = {"cpus": re.search(r"^cpus = ([\d.]+)", toml, re.M).group(1),
                  "memory_mb": int(re.search(r"^memory_mb = (\d+)", toml, re.M).group(1)),
                  "timeout": float(re.search(r"\[verifier\].*?^timeout_sec = ([\d.]+)", toml, re.M | re.S).group(1))}
        t["limits"] = limits
        source = "%s:%s" % (ARM_IMAGES, info["dockerhub_tag"])
        clean = "swebench-pro-v2-arm64:" + info["dockerhub_tag"]
        ours = [i for i in (clean, source) if sh("docker", "image", "inspect", i, check=False).returncode]  # not here before us
        sh("docker", "pull", "-q", "--platform", "linux/arm64", source, timeout=3600)
        meta = json.loads(sh("docker", "image", "inspect", source).stdout)[0]
        t.update(arch=meta["Architecture"], source=meta["RepoDigests"][0])
        t["before"] = probe(source, iid)
        if clean in ours:
            clean_image(source, clean, warm)
        t["after"] = probe(clean, iid)
        t["head"] = t["after"]["head"]
        tests, t["test_fix"] = tests_for(iid, task_dir, out, official)
        runs = out / iid / "fixed" if t["test_fix"] else out / iid  # results with and without a fix never mix
        for n in range(1, repeats + 1):
            for mode in ("gold", "empty"):
                t["runs"][mode].append(run_once(clean, task_dir, tests, mode, runs / ("%s-%d" % (mode, n)), limits))
    except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError, AttributeError, IndexError) as e:
        t["error"] = str(e)[-1500:]
    if rolling and "error" not in t:  # keep a failed task's images, to look into it
        for i in ours if rolling == "all" or verdict(t) != "valid" else []:
            sh("docker", "rmi", i, check=False)
    # a blocked download, e.g. a Go module that the fix adds; the sandbox does this on purpose
    logs = [p for p in (out / iid).glob("**/gold-*/*.txt") if p.stat().st_size < 50e6]
    t["offline_error"] = any(re.search(r"dial tcp: lookup |getaddrinfo (ENOTFOUND|EAI_AGAIN)", p.read_text(encoding="utf-8", errors="replace")) for p in logs)
    t["test_seconds"] = sum(int(p.read_text()) for p in (out / iid / ("fixed" if t.get("test_fix") else "")).glob("*/seconds.txt"))
    t["verdict"] = verdict(t)
    print("%-28s %s" % (t["project"], t["verdict"]), flush=True)
    if "error" not in t:
        (out / iid / "task.json").write_text(json.dumps(t))
    return t


def run_or_reuse(iid, info, task_dir, out, repeats, warm, official):
    """For --valid: a finished task is not tested again, unless it is valid and its image is gone."""
    saved = out / iid / "task.json"
    if saved.exists():
        t = json.loads(saved.read_text())
        have = not sh("docker", "image", "inspect", "swebench-pro-v2-arm64:" + info["dockerhub_tag"], check=False).returncode
        same = t.get("test_fix", False) == (not official and (HERE / "test_fixes" / (iid + ".diff")).exists())
        if same and t["verdict"] not in ("valid", "run error") or (same and t["verdict"] == "valid" and have):
            return t
    return run_task(iid, info, task_dir, out, repeats, "invalid", warm, official)


def report(tasks, out, minutes):
    ok = sum(t["verdict"] == "valid" for t in tasks)
    lines = ["# Validation result", "",
             "**%d of %d tasks are valid.** This run took %.0f minutes." % (ok, len(tasks), minutes), "",
             "V2 commit `%s`, ARM project commit `%s`." % (V2_COMMIT, ARM_COMMIT), "",
             "| Project | Verdict | Reference patch | Empty patch | Later commits before / after | Fix found before | Test minutes |",
             "|---|---|---|---|---|---|---|"]
    for t in tasks:
        b, a = t.get("before", {}), t.get("after", {})
        lines.append("| %s | %s | %s | %s | %s / %s | %s | %.0f |" % (
            t["project"], t["verdict"] + (" (test fixed)" if t.get("test_fix") else ""), ", ".join(t["runs"]["gold"]) or "-", ", ".join(t["runs"]["empty"]) or "-",
            b.get("extra_commits", "-"), a.get("extra_commits", "-"),
            {"leaked": "**yes**", "absent": "no"}.get(b.get("fix"), "-"), t["test_seconds"] / 60))
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "results.json").write_text(json.dumps(tasks, indent=1), encoding="utf-8")
    print("\n%d of %d valid. See %s" % (ok, len(tasks), out / "report.md"))


def self_test():
    good = {"project": "demo", "arch": "arm64", "head": "a", "base_commit": "a", "test_seconds": 60,
            "after": {"extra_commits": 0, "fix": "absent"}, "runs": {"gold": ["pass"] * 3, "empty": ["fail"] * 3}}
    runs = lambda g, e: dict(good, runs={"gold": g, "empty": e})
    for t, want in [(good, "valid"), (dict(good, arch="amd64"), "not an ARM image"), (dict(good, error="x"), "setup error"),
                    (dict(good, head="b"), "wrong starting commit"),
                    (dict(good, after={"extra_commits": 0, "fix": "leaked"}), "history not clean"),
                    (runs(["fail"] * 3, ["fail"] * 3), "reference patch fails"),
                    (dict(runs(["fail"] * 3, ["fail"] * 3), offline_error=True), "needs internet"),
                    (runs(["pass"] * 3, ["pass"] * 3), "empty patch passes"),
                    (runs(["pass", "fail"], ["fail"] * 2), "unstable"), (runs(["pass", "error"], ["fail"] * 2), "run error"),
                    (runs([], []), "run error")]:
        assert verdict(t) == want, (want, verdict(t))
    o = orders(["instance_p-%040x" % n for n in range(12)] + ["instance_q-%040x" % n for n in range(3)], "s")
    assert len(o) == 1 and len(set(o[0])) == 12  # small projects are left out
    assert orders(o[0], "s", {o[0][3]})[0] == o[0][:3] + o[0][4:]
    two = "diff --git a/x b/x\n+old\ndiff --git a/y b/y\n+keep\n"
    assert fix_tests(two, "diff --git a/x b/x\n+new\n") == "diff --git a/x b/x\n+new\ndiff --git a/y b/y\n+keep\n"
    judge = lambda i: {"id": i, "verdict": "valid" if int(i[-1], 16) % 2 else "unstable"}
    few, more = fill(o[0], 2, judge), fill(o[0], 4, judge)
    assert more[:len(few)] == few and sum(t["verdict"] == "valid" for t in few) == 2  # the next batch continues the first
    assert len(fill(o[0], 99, judge)) == 12
    # Real git repo with a "future" fix on a branch, a remote ref, a stash and an uncommitted file.
    with tempfile.TemporaryDirectory() as d:
        report([dict(good, verdict="valid")], Path(d), 1)
        r = Path(d) / "repo"
        g = lambda *a: sh("git", "-C", r, "-c", "user.name=t", "-c", "user.email=t@example.com", *a).stdout.strip()
        sh("git", "init", "-q", r)
        (r / "a.txt").write_text("bug")
        g("add", "."), g("commit", "-qm", "base"), g("tag", "v1")
        base = g("rev-parse", "HEAD")
        g("checkout", "-qb", "future")
        (r / "a.txt").write_text("fixed")
        g("commit", "-qam", "fix")
        fix = g("rev-parse", "HEAD")
        g("remote", "add", "origin", "https://example.invalid/x"), g("update-ref", "refs/remotes/origin/main", fix)
        g("checkout", "-q", base)
        (r / "a.txt").write_text("stashed"), g("stash")
        (r / "env.txt").write_text("keep me")
        (r / "a.txt").write_text("left over from the image build")
        env = "FIX=%s REPO_DIR='%s'\nexport FIX\n" % (fix, r.as_posix())
        look = lambda: sh("bash", "-c", env + PROBE).stdout.split()
        assert look()[2] == "leaked" and int(look()[1]) >= 1, look()
        sh("bash", HERE.joinpath("clean_history.sh").as_posix(), r.as_posix())
        assert look() == [base, "0", "absent"], look()
        assert (r / "a.txt").read_text() == "bug"
        assert (r / "env.txt").read_text() == "keep me" and g("tag") == "v1"
    print("self-test passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", type=Path, default=Path("work"))
    ap.add_argument("--workers", type=int, default=2, help="tasks at the same time")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--per-project", type=int, default=1)
    ap.add_argument("--seed", default="2026")
    ap.add_argument("--rolling", action="store_const", const="all", help="delete each task's images after its tests")
    ap.add_argument("--valid", type=int, metavar="N", help="per project: test until N tasks are valid, keep their images, delete the others")
    ap.add_argument("--warm", action="store_true", help="Go projects: compile once before the tests; needs 1-2 GB more disk per task")
    ap.add_argument("--official-tests", action="store_true", help="do not apply the corrections in test_fixes/")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    a.work.mkdir(parents=True, exist_ok=True)
    v2, arm = repo_at(V2_REPO, V2_COMMIT, a.work / "v2"), repo_at(ARM_REPO, ARM_COMMIT, a.work / "arm")
    info = {r["instance_id"]: r for r in json.loads(sh("git", "-C", arm, "show", ARM_COMMIT + ":swebench_pro/instances.json").stdout)}
    ids = [Path(p).name for p in sh("git", "-C", v2, "ls-tree", "--name-only", V2_COMMIT, "v2/tasks/").stdout.split()]
    have = [i for i in ids if i in info]
    chosen = [i for o in orders(have, a.seed, known_unstable()) for i in o] if a.valid else choose(have, a.per_project, a.seed)
    print("%d V2 tasks, %d with an ARM image, %d %s" % (len(ids), len(have), len(chosen), "candidates" if a.valid else "chosen"))
    for i in chosen if not a.valid else []:
        print("  " + i)
    if a.dry_run:
        return
    if platform.system() != "Linux" or platform.machine() not in ("aarch64", "arm64"):
        sys.exit("This needs an ARM64 Linux host.")
    print(sh("bash", HERE / "sandbox.sh", timeout=120).stdout, flush=True)  # stops here unless nothing can get out
    if shutil.disk_usage(str(a.work)).free < 100e9:
        sys.exit("Less than 100 GB free. Make space first.")
    sh("git", "-C", v2, "sparse-checkout", "set", "--no-cone", *["/v2/tasks/%s/" % i for i in chosen])
    sh("git", "-C", v2, "checkout", "-q", V2_COMMIT, timeout=900)
    out, start = a.work / "runs", time.time()
    tasks_dir = v2 / "v2" / "tasks"
    with ThreadPoolExecutor(a.workers) as pool:
        if a.valid:
            run = lambda i: run_or_reuse(i, info[i], tasks_dir / i, out, a.repeats, a.warm, a.official_tests)
            tasks = [t for g in pool.map(lambda o: fill(o, a.valid, run), orders(have, a.seed, known_unstable())) for t in g]
            (a.work / "valid.txt").write_text("".join(t["id"] + "\n" for t in tasks if t["verdict"] == "valid"))
        else:
            tasks = list(pool.map(lambda i: run_task(i, info[i], tasks_dir / i, out, a.repeats, a.rolling, a.warm, a.official_tests), chosen))
    report(tasks, a.work, (time.time() - start) / 60)


if __name__ == "__main__":
    main()
