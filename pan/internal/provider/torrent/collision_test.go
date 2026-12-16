package torrent

import (
	"context"
	"github.com/anacrolix/torrent/bencode"
	"github.com/anacrolix/torrent/metainfo"
	"os"
	"pandl/internal/engine"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// 仅合成元数据，不在 Windows 创建非法路径，不访问外部节点。
func TestSanitizedCollisionRefusesBeforeWriting(t *testing.T) {
	info := metainfo.Info{Name: "test", PieceLength: 16384, Pieces: make([]byte, 20), Files: []metainfo.FileInfo{
		{Path: []string{"a:b.txt"}, Length: 4}, {Path: []string{"a?b.txt"}, Length: 4},
	}}
	raw, err := bencode.Marshal(info)
	if err != nil {
		t.Fatal(err)
	}
	m := testManager(t, nil)
	m.testAdded = nil
	dir := t.TempDir()
	_, rel := layout(&info, dir)
	if rel(0) != rel(1) {
		t.Fatal("已分开映射，请改为验证两个真实成品")
	}
	path := filepath.Join(dir, rel(0))
	if err := os.WriteFile(path, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	err = m.fetch(ctx, &metainfo.MetaInfo{InfoBytes: raw}, &info, []int{0}, 4, dir, func(engine.FetchProgress) {})
	t.Logf("两个路径均映射到 %q，结果 %v", rel(0), err)
	if err == nil || !strings.Contains(err.Error(), "添加种子失败") {
		t.Fatalf("没有在加入前拒绝: %v", err)
	}
	if data, e := os.ReadFile(path); e != nil || string(data) != "keep" {
		t.Fatal("对照文件被改动")
	}
}
