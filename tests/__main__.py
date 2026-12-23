"""`python -m tests`: the whole suite, however little is installed.

With pytest (which CI installs) this is pytest. Without it, every test that needs
none of its fixtures still runs, and the rest are listed as skipped. The old runner
called those too, so every push failed from August to December and nobody could
tell a real failure from the noise.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import sys
import traceback

import tests as tests_pkg


def _without_pytest() -> int:
    passed, skipped, failures = 0, [], []
    for info in pkgutil.iter_modules(tests_pkg.__path__):
        if not info.name.startswith("test_"):
            continue
        try:
            module = importlib.import_module(f"tests.{info.name}")
        except ModuleNotFoundError as exc:
            if exc.name != "pytest":
                raise
            skipped.append(info.name)
            continue
        for name, test in sorted(vars(module).items()):
            if not name.startswith("test_") or not inspect.isfunction(test):
                continue
            label = f"{info.name}.{name}"
            if inspect.signature(test).parameters:
                skipped.append(label)
                continue
            try:
                test()
            except Exception:  # noqa: BLE001 - report everything
                failures.append(label)
                print(f"FAIL  {label}\n{traceback.format_exc()}")
            else:
                passed += 1
    print(f"\n{passed} passed, {len(failures)} failed, {len(skipped)} need pytest")
    return 1 if failures else 0


def main() -> int:
    try:
        import pytest
    except ModuleNotFoundError:
        return _without_pytest()
    return int(pytest.main(["-q", *tests_pkg.__path__, *sys.argv[1:]]))


if __name__ == "__main__":
    sys.exit(main())
