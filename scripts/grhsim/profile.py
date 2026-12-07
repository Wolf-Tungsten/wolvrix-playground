"""Per-action profiling for the event reference runs."""

from contextlib import contextmanager
from contextvars import ContextVar
import os

from .simplify import measure


_STEPS = ContextVar("grhsim_profile_steps", default=None)
_ACTIONS = {"read_sv", "run_pass", "store_json", "emit_grhsim_cpu_st_cpp"}


def worker_budget(action):
    hardware_threads = os.cpu_count() or 1
    budgets = {"read_sv": None, "hier-flatten": min(10, hardware_threads), "stats": hardware_threads,
               "emit_grhsim_cpu_st_cpp": min(8, hardware_threads)}
    return budgets.get(action, 1)


@contextmanager
def profile_actions(steps):
    token = _STEPS.set(steps)
    try:
        yield
    finally:
        _STEPS.reset(token)


class ProfiledSession:
    def __init__(self, session, steps):
        self.session = session
        self.steps = steps

    def __getattr__(self, name):
        action = getattr(self.session, name)
        if name not in _ACTIONS:
            return action

        def run(*args, **kwargs):
            result = None
            pass_name = args[0] if name == "run_pass" else name

            def invoke():
                nonlocal result
                result = action(*args, **kwargs)
                if not self.session.history()[-1]["success"]:
                    raise RuntimeError(f"{pass_name} failed")

            measure(self.steps, pass_name, worker_budget(pass_name), invoke)
            return result

        run.__name__ = action.__name__
        return run

    def __setattr__(self, name, value):
        if name in {"session", "steps"}:
            object.__setattr__(self, name, value)
        else:
            setattr(self.session, name, value)


def profile_session(session):
    steps = _STEPS.get()
    return ProfiledSession(session, steps) if steps is not None else session
