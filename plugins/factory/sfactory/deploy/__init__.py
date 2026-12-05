"""Production, for every product: environments, their instances and the places they run, read through a record and
health probes (docs/designs/deployments.md). The factory never deploys: the product's deployer does, and reports.

    settings.py   `[deploy]` in .factory.toml: what should run where (the product's promises)
    model.py      the types every face shows: an instance, its release, its health, its rollouts
    records.py    where rollouts are read from: GitHub Deployments, the factory engine's own deploys
    health.py     an instance's health, probed from outside
"""
