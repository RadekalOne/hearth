"""In-process watcher fixture only. No HTTP or startup path."""
from time import sleep
import os
from assignment import Assignment
if os.environ.get("WILLOW_SINGLE") != "supervised":
    raise RuntimeError("Disabled")
flow = Assignment(scenario=os.environ.get("WILLOW_SCENARIO", "answer"))
t = flow.gateway.trial
print("assignment", t.run_id, "start window 300s deadline 600s", flush=True)


def watch():
    observed = False
    while True:
        with t.lock:
            t.check_deadline()
            if t.brief_delivered and not observed:
                print("brief issued", sorted(t.issued), flush=True)
                observed = True
            if t.finished:
                try:
                    print("terminal", t.task()["state"], "grade", t.grade(), flush=True)
                finally:
                    flow.revoke()
                return
        sleep(.25)
