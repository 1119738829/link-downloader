package queue

import (
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

// 2.8.1 的代码审计（2026-12-13）里引擎的那一条（G1），别的 15 条在 tools/test_audit_281.py。

// knownBug 标出还没修的毛病：broken = 现在还是坏的。还坏着就跳过、写明编号；已经好了就报错，提醒把这一行去掉，
// 去掉以后下面的断言照常生效。item 是 2.9.0 任务书里的编号。
func knownBug(t *testing.T, item string, broken bool) {
	t.Helper()
	if !broken {
		t.Fatalf("%s 已经好了：去掉 knownBug 这一行", item)
	}
	t.Skipf("已知失败：%s", item)
}

// 下完以后，用户在当初的临时路径（文件名.pandl）上放了自己的文件夹：只移除记录、不删文件时，不能动它。
func TestAuditCompletedRemoval(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), nil)
	defer m.Close()
	srv := httptest.NewServer(&fileServer{data: randBytes(32 << 10), name: "movie.bin"})
	defer srv.Close()

	v := addURL(t, m, srv.URL+"/first")
	waitFor(t, "下载完成", func() bool { return status(m, v.ID) == StatusCompleted })
	v, err := m.Get(v.ID)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Dir(v.FilePath) != dl {
		t.Fatalf("没有下到指定的文件夹：%s", v.FilePath)
	}
	folder := v.FilePath + partialExt
	if err := os.Mkdir(folder, 0o700); err != nil {
		t.Fatal(err)
	}
	note := filepath.Join(folder, "user-note.txt")
	if err := os.WriteFile(note, []byte("test"), 0o600); err != nil {
		t.Fatal(err)
	}

	if err := m.Remove(v.ID, false); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(v.FilePath); err != nil {
		t.Fatalf("只移除记录，下好的文件应该还在：%v", err)
	}
	_, err = os.Stat(note)
	knownBug(t, "9F-02", os.IsNotExist(err))
	if err != nil {
		t.Fatalf("用户自己放的文件被删了：%v", err)
	}
}
