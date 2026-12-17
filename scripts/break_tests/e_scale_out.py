# Teacher's Break Scenario E (scale-out lag), run on 2026-12-17. See docs/break_test/teacher-scenarios-2026-12-17.md.
# Why this script exists: the notebook asks for a stopwatch on "how long until the second inference task can take
# traffic", with the collapse test running. A script gives every step a timestamp, and always sets the
# desired count back to 1 (the `finally` block), so a crash cannot leave a second Fargate task running and billing.
# Run from the repo root with AWS_PROFILE and BREAK_ALB set; needs `artillery` and the `aws` CLI.
import json, os, subprocess, sys, time

CLUSTER = os.environ["BREAK_CLUSTER"]
SERVICE = os.environ["BREAK_INFERENCE_SERVICE"]
TG_ARN = os.environ["BREAK_INFERENCE_TG"]  # the internal ALB target group the Gateway calls
ALB = os.environ["BREAK_ALB"].rstrip("/")
OUT = os.environ.get("BREAK_OUT", ".")
T0 = time.time()


def aws(*args):
    r = subprocess.run(["aws", *args, "--output", "json"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return json.loads(r.stdout) if r.stdout.strip() else None


def say(msg):
    line = "t+{:6.1f}s  {}".format(time.time() - T0, msg)
    print(line, flush=True)


def snapshot():
    svc = aws("ecs", "describe-services", "--cluster", CLUSTER, "--services", SERVICE)["services"][0]
    th = aws("elbv2", "describe-target-health", "--target-group-arn", TG_ARN)["TargetHealthDescriptions"]
    targets = sorted(d["TargetHealth"]["State"] for d in th)
    return svc["desiredCount"], svc["runningCount"], svc["pendingCount"], targets


def main():
    say("start collapse test (artillery)")
    art = subprocess.Popen(["artillery", "run", "--target", ALB, "--output", os.path.join(OUT, "e-artillery.json"),
                            "load-test/load-test.yml"], stdout=open(os.path.join(OUT, "e-artillery.txt"), "w"),
                           stderr=subprocess.STDOUT)
    scaled = False
    healthy_at = None
    last = None
    try:
        while True:
            elapsed = time.time() - T0
            if not scaled and elapsed >= 30:
                say("update-service desired-count 2")
                aws("ecs", "update-service", "--cluster", CLUSTER, "--service", SERVICE, "--desired-count", "2")
                scaled = True
                t_scale = time.time()
            snap = snapshot()
            if snap != last:
                say("desired={} running={} pending={} targets={}".format(*snap))
                last = snap
            if scaled and healthy_at is None and snap[3].count("healthy") >= 2:
                healthy_at = time.time() - t_scale
                say("SECOND TARGET HEALTHY, {:.1f}s after update-service".format(healthy_at))
                break
            if elapsed > 600:
                say("gave up after 600 s")
                break
            time.sleep(3)
        say("artillery still running: {}".format(art.poll() is None))
        art.wait()
        say("artillery finished, exit code {}".format(art.returncode))
    finally:
        pass  # nothing to undo here; the reset is in __main__
    return healthy_at


if __name__ == "__main__":
    try:
        main()
    finally:
        # BREAK_KEEP=1 leaves the second task up so the caller can measure with two tasks and then reset by hand.
        if os.environ.get("BREAK_KEEP") != "1":
            say("SAFETY: desired-count back to 1")
            aws("ecs", "update-service", "--cluster", CLUSTER, "--service", SERVICE, "--desired-count", "1")
