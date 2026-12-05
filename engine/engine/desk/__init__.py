"""The Factory Desk: one page, served by the control plane, to see what the factory is doing (docs/designs/desk.md).

    python -m engine.desk          serve it on engine.toml's `listen` (127.0.0.1:8245 by default)

`server.py` holds the request path and its safety checks, `pages.py` the HTML, `repos.py` the reads beyond the
engine (a repo's factory pin, CI and factory PRs). Everything the engine knows comes from `engine.ops`, the read the
CLI shares. Standard library only on top of the engine's own dependencies.
"""
