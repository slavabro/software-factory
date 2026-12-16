"""Reporting to the principal: one page per piece of work (docs/designs/308-reporting-to-the-principal).

    model     the report's data contract (what a template is handed), its checks, who may write which part, the answers
    layout    which template file a report gets (by name), the template lint
    page      a report and a template as one page: a host document that frames the template in a locked box
    text      the same report as plain text for a terminal
    cli       `factory report ...`

A template is one self-contained HTML file that draws itself from the report's data; the factory fills the data and keeps
the box the template runs in. Standard library only.
"""
