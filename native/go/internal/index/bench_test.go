package index

import (
	"fmt"
	"testing"
)

func benchmarkFile(i int, extra string) string {
	return fmt.Sprintf("import { f%[2]d } from \"./m%[2]d.js\";\nexport function f%[1]d(a) {\n  const b = a.map((x) => x + %[1]d);\n  return f%[2]d(b);\n}\nexport const g%[1]d = (db) => db.prepare(\"SELECT id FROM t%[3]d\").all();\n%[4]s", i, i-1, i%10, extra)
}

// BenchmarkIndex times a full build, and an update after one changed file, at one and at two times the load. Both give the same index.
//
//	go test -run '^$' -bench Index ./internal/index
func BenchmarkIndex(b *testing.B) {
	for _, files := range []int{400, 800} {
		r := newRepo(b)
		all := tree{"src/m0.js": "export const f0 = (x) => x;\n"}
		for i := 1; i < files; i++ {
			all[fmt.Sprintf("src/m%d.js", i)] = benchmarkFile(i, "")
		}
		first := r.commit(all)
		second := r.commit(tree{fmt.Sprintf("src/m%d.js", files-1): benchmarkFile(files-1, "export const added = 1;\n")})
		full, again := r.build(first), r.build(second)
		b.Run(fmt.Sprintf("build/%d", files), func(b *testing.B) {
			for b.Loop() {
				full = r.build(first)
			}
		})
		b.Run(fmt.Sprintf("update/%d", files), func(b *testing.B) {
			for b.Loop() {
				if r.update(full, second).Digest != again.Digest {
					b.Fatal("an update differs from a full build")
				}
			}
		})
	}
}
