---
type: regex
target: { source: file, path: out/review/review.json }
pattern: '^(?=[\s\S]*\{(?=[^{}]*"name":\s*"code")(?=[^{}]*"reported":\s*true)(?=[^{}]*"looked_at":\s*"[^"]+")[^{}]*\})(?=[\s\S]*\{(?=[^{}]*"name":\s*"architect")(?=[^{}]*"reported":\s*true)(?=[^{}]*"looked_at":\s*"[^"]+")[^{}]*\})'
---
