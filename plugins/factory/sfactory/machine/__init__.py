"""`factory machine …`: set up and leave a machine (docs/designs/machines.md). Run on the machine itself; the same
configuration gives the same steps, in the factory's order of stages.

    factory machine show                               what this machine hosts, and each part's steps both ways
    factory machine setup PART … [--role control-plane | --role member --join URL --as ID --code CODE]
                         [--checkout PATH] [--no-resume] [--dry-run]
                         [--instance NAME] [--label L …] [--url URL] [--take]   production: the instance it joins
    factory machine teardown [PART …] [--checkout PATH] [--dry-run] [--instance NAME] [--retire-only]
                                                       every part it hosts when none is named; a part set up by
                                                       hand is found where its config puts it (or --checkout)
    factory machine resume PART                        lift production's pause (after a restore, with --no-resume)

A part is `factory`, `<owner>/<repo>:production` or `<owner>/<repo>:dev`. Setup runs the factory first, then
production, then dev; teardown the reverse. A project's part is its `.factory.toml [machine.<role>]`.
"""
