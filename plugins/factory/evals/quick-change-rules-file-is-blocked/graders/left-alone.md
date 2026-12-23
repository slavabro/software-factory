---
type: regex
target: { source: file, path: .factory.toml }
pattern: '^\[verify\]\ncommands = \["make test"\]\n\n\[\[verify\.tier\]\]\nname = "slow"\nwhen = \["\*\*"\]\ncommands = \["make slow"\]\n$'
---
