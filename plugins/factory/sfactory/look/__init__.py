"""Looking at a page is a step the factory runs (docs/factory-sdlc.md, `factory:look`). A design asks for looks (spec.py:
page, widths, colour schemes; settings.py: the project's [look] and what each value may be); a `Driver` (port.py) takes
each one, the first real one being Chrome over the DevTools Protocol (providers/); run.py serves the project's own app
and keeps what was seen: images to read and facts to check. It runs in a flow step, outside the agent's box, which
cannot start a browser. Generic: no project's pages or paths are named here."""
