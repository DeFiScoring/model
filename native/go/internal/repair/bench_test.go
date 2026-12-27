package repair

import (
	"fmt"
	"testing"
)

// BenchmarkRepair is the old measurement: time to reproduce a seeded failure, and to reproduce and repair it.
// Each extra module has a test, and each test reaches the defective module. So a larger size means more affected tests.
func BenchmarkRepair(b *testing.B) {
	for _, size := range []int{10, 20} {
		extra := map[string]string{}
		for i := range size {
			extra[fmt.Sprintf("src/extra%d.mjs", i)] = fmt.Sprintf("import { buildNarrative } from \"./narrative.mjs\";\nexport const text%d = (s) => buildNarrative({ model: \"m\" }, s).text;\n", i)
			extra[fmt.Sprintf("test/extra%d.test.mjs", i)] = heading + fmt.Sprintf("import { text%d } from \"../src/extra%d.mjs\";\ntest(\"text %d\", () => assert.equal(text%d(\"a\"), \"a.\"));\n", i, i, i, i)
		}
		b.Run(fmt.Sprintf("reproduce/%d", size), func(b *testing.B) {
			f := seeded(b, node(b), nil, extra)
			for b.Loop() {
				if d, err := Diagnose(b.Context(), f.Failing, f.Tools); err != nil || d.Classification.Kind != "code" {
					b.Fatal(d.Classification, err)
				}
			}
		})
		b.Run(fmt.Sprintf("repair/%d", size), func(b *testing.B) {
			f := seeded(b, node(b), nil, extra)
			for b.Loop() {
				if r := mustRepair(b, f.Options); r.Status != "verified" {
					b.Fatal(r.Status)
				}
			}
		})
	}
}
