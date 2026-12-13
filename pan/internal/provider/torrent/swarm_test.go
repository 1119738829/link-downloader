package torrent

import (
	"bytes"
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/anacrolix/torrent"
	"github.com/anacrolix/torrent/bencode"
	"github.com/anacrolix/torrent/merkle"
	"github.com/anacrolix/torrent/metainfo"
	infohash_v2 "github.com/anacrolix/torrent/types/infohash-v2"

	"pandl/internal/engine"
	"pandl/internal/share"
)

// v2Torrent 做一个只有 v2 的种子（BEP 52），文件写在 parent\<名字>\ 下。
func v2Torrent(t *testing.T, parent, name string, files map[string][]byte) *metainfo.MetaInfo {
	t.Helper()
	const piece = 64 << 10
	info := metainfo.Info{Name: name, PieceLength: piece, MetaVersion: 2, FileTree: metainfo.FileTree{Dir: map[string]metainfo.FileTree{}}}
	layers := map[string]string{}
	for rel, data := range files {
		p := filepath.Join(parent, name, filepath.FromSlash(rel))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, data, 0o644); err != nil {
			t.Fatal(err)
		}
		var pieces [][32]byte
		for i := 0; i < len(data); i += piece {
			h := merkle.NewHash()
			_, _ = h.Write(data[i:min(i+piece, len(data))])
			var sum [32]byte
			if len(data) > piece {
				copy(sum[:], h.SumMinLength(nil, piece))
			} else {
				copy(sum[:], h.Sum(nil))
			}
			pieces = append(pieces, sum)
		}
		root := pieces[0]
		if len(pieces) > 1 {
			layer := ""
			for _, s := range pieces {
				layer += string(s[:])
			}
			zero := merkle.NewHash() // 凑够 2 的整数次幂：一整块全是零的叶子
			var pad [32]byte
			copy(pad[:], zero.SumMinLength(nil, piece))
			root = merkle.RootWithPadHash(pieces, pad)
			layers[string(root[:])] = layer
		}
		node := info.FileTree
		parts := strings.Split(rel, "/")
		for _, d := range parts[:len(parts)-1] {
			if _, ok := node.Dir[d]; !ok {
				node.Dir[d] = metainfo.FileTree{Dir: map[string]metainfo.FileTree{}}
			}
			node = node.Dir[d]
		}
		node.Dir[parts[len(parts)-1]] = metainfo.FileTree{File: metainfo.FileTreeFile{Length: int64(len(data)), PiecesRoot: string(root[:])}}
	}
	ib, err := bencode.Marshal(&info) // 传指针：文件树的编码方法挂在指针上
	if err != nil {
		t.Fatal(err)
	}
	return &metainfo.MetaInfo{InfoBytes: ib, PieceLayers: layers}
}

// 只有 v2 的磁力链接：从别的用户那里拿种子信息，只下勾选的文件，内容对。
func TestV2Magnet(t *testing.T) {
	files := map[string][]byte{"a.bin": random(500 << 10), "sub/b.bin": random(200 << 10), "小.txt": random(3 << 10)}
	parent := t.TempDir()
	mi := v2Torrent(t, parent, "新版种子", files)
	seeder := seedInfo(t, parent, mi, 0)
	m := testManager(t, seeder)
	h := infohash_v2.HashBytes(mi.InfoBytes)
	uri := "magnet:?xt=urn:btmh:1220" + h.HexString() + "&dn=x"
	links := share.Detect("看这个 " + uri + " 哈").Shares
	if len(links) != 1 || links[0].ID != h.HexString()[:40] || links[0].Extra["kind"] != "magnet" {
		t.Fatalf("没认出来：%+v", links)
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	sess, err := NewProvider(m).Open(ctx, links[0], "")
	if err != nil {
		t.Fatal(err)
	}
	s := sess.(*session)
	root, _ := s.List(ctx, "")
	if s.Title() != "新版种子" || len(root) != 3 || !root[0].IsDir || root[0].Name != "sub" {
		t.Fatalf("目录不对：%q %+v", s.Title(), root)
	}
	var pick []share.Entry
	for _, e := range root {
		if !e.IsDir {
			pick = append(pick, e)
		}
	}
	_, size, raw, err := s.Bundle(pick)
	if err != nil || size != int64(len(files["a.bin"])+len(files["小.txt"])) {
		t.Fatalf("Bundle：%d %v", size, err)
	}
	src, err := NewResolver(m).Resolve(ctx, raw, false)
	if err != nil {
		t.Fatal(err)
	}
	dest := filepath.Join(t.TempDir(), "新版种子.pandl")
	if err := src.Fetch(ctx, dest, func(engine.FetchProgress) {}); err != nil {
		t.Fatal(err)
	}
	for _, rel := range []string{"a.bin", "小.txt"} {
		got, err := os.ReadFile(filepath.Join(dest, rel))
		if err != nil || !bytes.Equal(got, files[rel]) {
			t.Fatalf("%s 内容不对：%v", rel, err)
		}
	}
	if left, _ := os.ReadDir(dest); len(left) != 2 {
		t.Fatalf("下载文件夹里应该只有勾选的两个文件，实际 %d 个", len(left))
	}
}

// 只有一个文件的 v2 种子：直接就是那个文件，不套文件夹。
func TestV2SingleFile(t *testing.T) {
	data := random(300 << 10)
	parent := t.TempDir()
	mi := v2Torrent(t, parent, "电影.mkv", map[string][]byte{"电影.mkv": data})
	info, err := mi.UnmarshalInfo()
	if err != nil || !single(&info) {
		t.Fatalf("应该算单文件种子：%v", err)
	}
	// 单文件种子的数据就在 parent\电影.mkv（不在同名文件夹里）
	if err := os.Rename(filepath.Join(parent, "电影.mkv", "电影.mkv"), filepath.Join(parent, "x")); err != nil {
		t.Fatal(err)
	}
	if base, rel := layout(&info, `C:\下载\电影.mkv.pandl`); filepath.Join(base, rel(0)) != filepath.Clean(`C:\下载\电影.mkv.pandl`) {
		t.Fatalf("写到了 %s", filepath.Join(base, rel(0)))
	}
	s := open(t, testManager(t, nil), mi)
	if root, _ := s.List(context.Background(), ""); len(root) != 1 || root[0].IsDir || root[0].Name != "电影.mkv" {
		t.Fatalf("列表 %+v", root)
	}
}

// 连上的用户手里没有数据（大家都在等做种的人）：说清楚，不要一直显示「等对方发送数据」。
func TestPeersWithoutData(t *testing.T) {
	mi, _ := seed(t, t.TempDir(), "没人做种.bin", map[string][]byte{"": random(400 << 10)}, 0)
	cfg := torrent.NewDefaultClientConfig() // 另一个也在等数据的用户
	cfg.DataDir = t.TempDir()
	cfg.NoDHT, cfg.DisableTrackers, cfg.DisableIPv6, cfg.ListenPort = true, true, true, 0
	cfg.ListenHost = func(string) string { return "127.0.0.1" }
	empty, err := torrent.NewClient(cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer empty.Close()
	et, err := empty.AddTorrent(mi)
	if err != nil {
		t.Fatal(err)
	}
	<-et.GotInfo()
	et.DownloadAll()
	m := testManager(t, empty)
	s := open(t, m, mi)
	root, _ := s.List(context.Background(), "")
	_, _, raw, _ := s.Bundle(root)
	src, err := NewResolver(m).Resolve(context.Background(), raw, false)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	ctx = engine.WithPhaseReporter(ctx, func(p string) {
		t.Log(p)
		if p == "连上了 1 个用户，但他们手里都没有这个文件的数据（做种的人太少）" {
			cancel()
		}
	})
	if err := src.Fetch(ctx, filepath.Join(t.TempDir(), "x.pandl"), func(engine.FetchProgress) {}); !errors.Is(err, context.Canceled) {
		t.Fatalf("没有等到那句提示：%v", err)
	}
}

func TestTrackerList(t *testing.T) {
	var n atomic.Int32 // 两个列表是同时取的
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n.Add(1)
		_, _ = w.Write([]byte("udp://a.example:1/announce\r\n\r\nhttp://b.example/announce\nwss://c.example\n乱七八糟\nudp://a.example:1/announce\n"))
	}))
	defer srv.Close()
	old := trackerLists
	trackerLists = [][]string{{"http://127.0.0.1:1/坏的"}, {srv.URL + "/1", srv.URL + "/2"}} // 第一组取不到，用第二组
	defer func() { trackerLists = old }()
	m := New(t.TempDir(), srv.Client())
	if err := os.MkdirAll(m.dir, 0o755); err != nil {
		t.Fatal(err)
	}
	if list, stale := m.trackers(); !stale || !slices.Equal(list, extraTrackers) {
		t.Fatalf("还没取过：应该用内置的 %v %v", list, stale)
	}
	if got := m.fetchTrackers(context.Background()); !slices.Equal(got, []string{"udp://a.example:1/announce", "http://b.example/announce"}) || n.Load() != 2 {
		t.Fatalf("取到 %v（请求 %d 次）", got, n.Load())
	}
	list, stale := m.trackers()
	if stale || len(list) != 2+len(extraTrackers) || list[0] != "udp://a.example:1/announce" {
		t.Fatalf("存下来的不对：%v %v", list, stale)
	}
	yesterday := time.Now().Add(-25 * time.Hour)
	if err := os.Chtimes(m.trackerPath(), yesterday, yesterday); err != nil {
		t.Fatal(err)
	}
	if list, stale := m.trackers(); !stale || len(list) == 0 {
		t.Fatal("过了一天应该重新取，同时旧的先用着")
	}
}

// 私有种子（PT 站）：不能加公开 Tracker。
func TestPrivateTorrentTrackers(t *testing.T) {
	for _, private := range []bool{false, true} {
		parent := t.TempDir()
		mi, seeder := seed(t, parent, "pt.bin", map[string][]byte{"": random(100 << 10)}, 0)
		if private {
			info, _ := mi.UnmarshalInfo()
			info.Private = &private
			mi.InfoBytes, _ = bencode.Marshal(info)
			seeder = seedInfo(t, parent, mi, 0)
		}
		m := testManager(t, nil)
		m.noTrackers = false
		if err := os.MkdirAll(m.dir, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(m.trackerPath(), []byte("udp://a.example:1/announce\n"), 0o644); err != nil { // 刚取过：不会再上网取
			t.Fatal(err)
		}
		var added *torrent.Torrent
		m.testAdded = func(tt *torrent.Torrent) { added = tt; tt.AddClientPeer(seeder) }
		s := open(t, m, mi)
		root, _ := s.List(context.Background(), "")
		_, _, raw, _ := s.Bundle(root)
		src, err := NewResolver(m).Resolve(context.Background(), raw, false)
		if err != nil {
			t.Fatal(err)
		}
		ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
		count := 0
		err = src.Fetch(ctx, filepath.Join(t.TempDir(), "pt.pandl"), func(engine.FetchProgress) {
			got := added.Metainfo()
			count = 0
			for _, tier := range got.AnnounceList {
				count += len(tier)
			}
		})
		cancel()
		if err != nil {
			t.Fatal(err)
		}
		if want := 1 + len(extraTrackers); private && count != 0 || !private && count != want {
			t.Fatalf("私有=%v：加了 %d 个 Tracker", private, count)
		}
	}
}

func TestIdleReason(t *testing.T) {
	for _, c := range []struct {
		conns, have, missing int
		started, noDHT       bool
		waited               time.Duration
		want                 string
	}{
		{0, 0, 10, false, false, 6 * time.Second, "正在寻找"},
		{0, 0, 10, false, false, 2 * time.Minute, "可能已经没人做种"},
		{0, 0, 10, false, true, 40 * time.Second, "没有转发 UDP"},
		{0, 0, 10, true, false, 6 * time.Second, "暂时没有可连接的用户"},
		{3, 0, 10, false, false, 6 * time.Second, "连上了 3 个用户，但他们手里都没有"},
		{3, 0, 2, true, false, 6 * time.Second, "没有剩下的部分"},
		{3, 5, 10, false, true, 6 * time.Second, "在排队"},
	} {
		if got := idleReason(c.conns, c.have, c.missing, c.started, c.noDHT, c.waited); !strings.Contains(got, c.want) {
			t.Errorf("%+v：%q", c, got)
		}
	}
}

func TestLastPort(t *testing.T) {
	m := New(t.TempDir(), nil)
	_ = os.MkdirAll(m.dir, 0o755)
	if m.lastPort() != 0 {
		t.Fatal("第一次应该是 0（随机）")
	}
	m.savePort(45678)
	if m.lastPort() != 45678 {
		t.Fatal("没记住端口")
	}
	_ = os.WriteFile(m.portPath(), []byte("80"), 0o644)
	if m.lastPort() != 0 {
		t.Fatal("不合适的端口不能用")
	}
}
