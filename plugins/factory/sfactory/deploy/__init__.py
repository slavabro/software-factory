"""Production, for every product: environments, their instances and the places they run, read through a record and
health probes (docs/designs/deployments.md). The factory never deploys: the product's deployer does, and reports.

    settings.py   `[deploy]` in .factory.toml: what should run where (the product's promises)
    policy.py     how releases reach each environment: every delivery setting, its options and their words
    write.py      a change to that policy, as new .factory.toml text and what it changes
    releases.py   what can ship: the releases, newest first, with CI's verdict on each
    model.py      the types every face shows: an instance, its release, its health, its rollouts
    records.py    where rollouts are read from: GitHub Deployments, the factory engine's own deploys
    health.py     an instance's health, probed from outside
    facts.py      an environment's facts for a reader (an incident report): releases, health, pause, rollouts
"""
