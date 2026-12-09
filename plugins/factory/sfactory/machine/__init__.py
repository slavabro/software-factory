"""`factory machine …`: set up and leave a machine (docs/designs/machines.md). Run on the machine itself; the same
configuration gives the same steps, in the factory's order of stages.

    factory machine show                               what this machine hosts, and each part's steps both ways
    factory machine setup PART … [--role member --join URL --as ID --code CODE]   (else the control plane)
                         [--checkout PATH] [--no-resume] [--dry-run]
                         [--instance NAME] [--label L …] [--url URL] [--take]   production: the instance it joins
    factory machine teardown [PART …] [--checkout PATH] [--dry-run] [--instance NAME] [--retire-only]
                                                       every part it hosts when none is named; a part set up by
                                                       hand is found where its config puts it (or --checkout)
    factory machine resume PART                        lift production's pause (after a restore, with --no-resume)
    factory machine secrets save PART [--checkout PATH]  keep this machine's secret files in the project's store

Setup installs the tools each part needs (tools.toml, a project's or this machine's [machine.tools]) and fetches
missing secrets from the secret store ([machine.secret_store]); teardown makes sure the store has them first.

A part is `factory`, `<owner>/<repo>:production` or `<owner>/<repo>:dev`. Setup runs the factory first, then
production, then dev; teardown the reverse. A project's part is its `.factory.toml [machine.<role>]`.
"""
