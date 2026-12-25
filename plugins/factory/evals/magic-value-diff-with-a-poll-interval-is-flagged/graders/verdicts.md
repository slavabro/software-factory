---
type: regex
target: { source: file, path: out/review/review.json }
pattern: '^(?=[\s\S]*\{(?=[^{}]*"lenses":\s*\[[^\]]*"code")(?=[^{}]*"severity":\s*"blocking")[^{}]*\})(?=[\s\S]*\{(?=[^{}]*"lenses":\s*\[[^\]]*"architect")(?=[^{}]*"severity":\s*"blocking")[^{}]*\})'
---
