# robot/test_*.py are standalone scripts (run with uv --with opencv...), not pytest suites.
collect_ignore_glob = ["test_*.py"]
