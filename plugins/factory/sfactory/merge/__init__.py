"""The merge gate: whether a pull request may land, and landing it, the same for every project and every forge.

    model     the facts a decision reads (a pull request, its checks, what it changed) and the verdict it gives
    decide    the verdict, a pure function of those facts and the project's policy; the code-or-world classifier
    forge     the port a forge implements; github.py is its binding over `gh`
    land      gate, bring current, wait, re-run what the world ended, merge pinned to the head, watch the deploy

The design is docs/designs/merge-gate.md; a project's side is `[merge]` in `.factory.toml` (docs/factory-toml.md).
Standard library only.
"""
