# #244: Upgrade Temporal server and admin-tools to 1.32.3: review

**Verdict:** small and safe to approve: three image tags move from 1.32.0 to 1.32.3 in one file.

**What changes:** the engine's own Temporal server and its two admin-tools helpers (schema setup, namespace setup) run the newest patch of the same line. The release notes name security fixes; they mention no database migration.

**Checked before the change lands:** the schema folder is the same between the two versions (if it is not, the build stops and says so), and nothing in the engine calls the one API whose permission rule tightened.

**After the merge (once, on the engine's machine):** back up the database volume, run `factory engine install`, check cluster health, the UI and one flow run. To go back, restore the three tags and install again.

**Decisions for you:** none required. Open: no advisory IDs are published in the notes; I recommend going ahead regardless.

## Modified Files

- `engine/infra/docker-compose.yml`
  `temporal-schema`, `temporal` and `temporal-setup` images: 1.32.0 → 1.32.3

Totals: 0 new, 1 modified, 0 deleted
