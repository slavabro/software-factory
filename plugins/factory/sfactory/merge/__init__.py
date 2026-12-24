"""The merge gate: whether a pull request may land, and landing it, the same for every project and every forge.

    model     the facts a decision reads (a pull request, its checks, what it changed) and the verdict it gives
    decide    the rules a pull request must meet to land (`permits`), pure; the code-or-world classifier
    forge     the port a forge implements; github.py is its binding over `gh`
    checks    wait for the checks on a pull request's head
    lane      one way onto the default branch: each change tested on the branch as it is, then landed

The design is docs/designs/merge-gate.md; a project's side is `[merge]` in `.factory.toml` (docs/factory-toml.md).
Standard library only.
"""
