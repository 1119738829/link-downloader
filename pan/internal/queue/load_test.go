package queue

import (
	"os"
	"pandl/internal/config"
	"path/filepath"
	"testing"
)

func TestMixedTasks(t *testing.T) {
	d := t.TempDir()
	path := filepath.Join(d, "tasks.json")
	raw := []byte(`{"tasks":[{"id":"a","status":"paused","name":"keep","future":1},null,{"id":"b","status":"what"},{"id":"a","status":"running"},{"id":"bad","size":"?"},{"id":"c","status":"running"}]}`)
	if err := os.WriteFile(path, raw, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path+".broken", []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(d, "settings.json"), []byte(`{"maxConcurrent":6,"proxy":[],"speedLimitKB":null}`), 0600); err != nil {
		t.Fatal(err)
	}
	m, err := New(Options{DataDir: d, Defaults: config.Defaults(d)})
	if err != nil {
		t.Fatal(err)
	}
	got := m.List()
	m.Close()
	if len(got) != 2 || got[0].Name != "keep" || got[0].Status != StatusPaused || got[1].ID != "c" || got[1].Status != StatusQueued {
		t.Errorf("tasks: %+v", got)
	}
	if m.Settings().MaxConcurrent != 6 {
		t.Error("lost valid setting")
	}
	if b, _ := os.ReadFile(path + ".broken"); string(b) != "mine" {
		t.Error("replaced other file")
	}
	backups, _ := filepath.Glob(path + ".broken*")
	for _, p := range backups {
		if b, _ := os.ReadFile(p); string(b) == string(raw) {
			return
		}
	}
	t.Error("no backup")
}
