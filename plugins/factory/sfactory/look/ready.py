"""Can this project be looked at? A project with a UI must say how to serve it (`[look] serve`); one without a UI is not asked.
Static: it reads settings and starts nothing (that the app starts is proved by `factory look` itself)."""

from __future__ import annotations

from .. import config as config_mod
from .. import practices

UI_PRACTICE = "frontend"


def problems(cfg: config_mod.Config) -> list[str]:
    """One line per gap, empty when the project can be looked at or has no UI."""
    if cfg.look.serve:
        return []
    for practice, applies, why in practices.applicability(cfg):
        if practice.name == UI_PRACTICE and applies:
            return [f"this project has a UI ({why}) and .factory.toml has no `[look] serve`, so no page can be looked at: "
                    "add one (`factory doc show factory-toml`, its [look] section)"]
    return []
