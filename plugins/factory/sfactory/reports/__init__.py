"""The engine's report of a piece of work (docs/designs/308-reporting-to-the-principal, amended by 368): one page of facts per piece of work.

    model     the report's data contract (the engine's facts), its checks, where reports live, the one writer
    fill      the engine's write: the facts of a run, after every change to it
    layout    which template file a report gets (by name), the template lint
    page      a report and a template as one page: a host document that frames the template in a locked box
    text      the same report as plain text for a terminal
    cli       `factory report ...`

A template is one self-contained HTML file that draws itself from the report's data; the engine fills the data and the factory
keeps the box the template runs in. What the principal reads before a decision is not here: it is `brief.md`, a document a
step makes (skill `report`). Standard library only.
"""
