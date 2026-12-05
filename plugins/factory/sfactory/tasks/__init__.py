"""Tasks in a tracker (docs/designs/backlog.md): the model, the tracker port and its adapters, the projection store
and the project's settings. Layers, each with one duty (plugins/factory/rules/engineering.md, section 3):

    model.py        Task, Draft, Change and their rules; no I/O
    port.py         the tracker port, its capabilities and the adapters' registry
    providers/      the adapters, the only code that talks to a tracker
    store.py        the projection (tasks.db), the only code with SQL
    settings.py     .factory/tasks.toml and .factory/actions.toml
    steps.py        what a flow's task blocks run (`factory task step …`): the only writers of a task
"""
