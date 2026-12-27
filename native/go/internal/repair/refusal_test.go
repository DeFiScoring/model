package repair

import "testing"

func TestAPatchOfABinaryFileIsRefused(t *testing.T) {
	binary, text := "a\xffb\n", "a\n"
	for _, c := range []struct {
		before string
		after  string
		path   string
	}{{text, binary, "src/a.mjs"}, {binary, text, "src/a.mjs"}, {text, text, "src/\xff.mjs"}} {
		_, err := MakePatch("example/x", "", Tree{Files: map[string]string{"src/a.mjs": c.before}}, map[string]*string{c.path: &c.after})
		wantCode(t, err, "patch_of_a_binary_file")
	}
}

// A task that another run sealed is not reported as the work of this run.
func TestARepairDoesNotTakeOverTheTaskOfAnotherRun(t *testing.T) {
	f := seeded(t, node(t), nil, nil)
	f.TaskID = "task.shared"
	mustRepair(t, f.Options)
	_, err := Repair(t.Context(), f.Options)
	wantCode(t, err, "task_exists")
}
