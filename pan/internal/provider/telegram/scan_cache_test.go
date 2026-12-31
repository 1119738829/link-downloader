package telegram

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/gotd/td/bin"
	"github.com/gotd/td/tg"

	"pandl/internal/account"
	"pandl/internal/problem"
)

func TestChannelScanBoundToLogin(t *testing.T) {
	m := testManager(t)
	s := m.newSession(Peer{Kind: kindChannel, ID: 30, Hash: 1, Title: "频道"}, "")
	s.collectPage(&scanPos{}, &ScanResult{Kind: KindVideo}, &tg.MessagesMessages{
		Messages: []tg.MessageClass{protectedVideo(501, &tg.PeerChannel{ChannelID: 30})},
	}, scanPage)
	if reqs, _, err := m.TaskRequests(s.id, []string{"501"}, "test"); err != nil || len(reqs) != 1 {
		t.Fatalf("原账号应可选择已扫描的结果，got %d %v", len(reqs), err)
	}
	if err := m.store.setUser(&User{ID: 2}); err != nil {
		t.Fatal(err)
	}
	if reqs, _, err := m.TaskRequests(s.id, []string{"501"}, "test"); !errors.Is(err, ErrSessionExpired) || len(reqs) != 0 {
		t.Fatalf("旧账号的频道扫描结果不可继续使用，得到 %d 项任务，错误 %v", len(reqs), err)
	}
}

type sampleChannel struct {
	channel         tg.Channel
	full            tg.ChannelFull
	posts           []*tg.Message
	offsets         []int
	denied          bool
	protectedOnFull bool
	inexact         bool
}

func newSampleChannel() *sampleChannel {
	s := &sampleChannel{
		channel: tg.Channel{ID: 79, AccessHash: 77, Title: "测试频道", Username: "sample_channel", Broadcast: true, Photo: &tg.ChatPhotoEmpty{}},
		full:    tg.ChannelFull{ID: 79, Pts: 8, ChatPhoto: &tg.PhotoEmpty{}},
	}
	for _, id := range []int{105, 103, 101} {
		msg := protectedVideo(id, &tg.PeerChannel{ChannelID: 79})
		msg.Noforwards = false
		doc := msg.Media.(*tg.MessageMediaDocument).Document.(*tg.Document)
		doc.ID, doc.FileReference = int64(700+id), []byte("never-store-this-reference")
		s.posts = append(s.posts, msg)
	}
	return s
}

func (s *sampleChannel) api() *tg.Client {
	return tg.NewClient(&fakeTG{answer: func(input bin.Encoder) (bin.Encoder, error) {
		chats := []tg.ChatClass{&s.channel}
		switch req := input.(type) {
		case *tg.ChannelsGetChannelsRequest:
			if s.denied {
				chats = []tg.ChatClass{&tg.ChannelForbidden{ID: s.channel.ID}}
			}
			return &tg.MessagesChats{Chats: chats}, nil
		case *tg.ContactsResolveUsernameRequest:
			if s.denied {
				return nil, errInaccessible
			}
			return &tg.ContactsResolvedPeer{Peer: &tg.PeerChannel{ChannelID: s.channel.ID}, Chats: chats}, nil
		case *tg.ChannelsGetFullChannelRequest:
			if s.protectedOnFull {
				c := s.channel
				c.Noforwards = true
				chats = []tg.ChatClass{&c}
			}
			return &tg.MessagesChatFull{FullChat: &s.full, Chats: chats}, nil
		case *tg.MessagesGetSearchCountersRequest:
			return &tg.MessagesSearchCounterVector{Elems: []tg.MessagesSearchCounter{
				{Filter: &tg.InputMessagesFilterVideo{}, Count: len(s.posts)},
				{Filter: &tg.InputMessagesFilterDocument{}, Count: len(s.posts)},
				{Filter: &tg.InputMessagesFilterPhotos{}, Count: len(s.posts)},
			}}, nil
		case *tg.MessagesSearchRequest:
			s.offsets = append(s.offsets, req.OffsetID)
			page := &tg.MessagesChannelMessages{Pts: s.full.Pts, Chats: chats, Count: len(s.posts), Inexact: s.inexact}
			for _, post := range s.posts {
				if req.OffsetID == 0 || post.ID < req.OffsetID {
					page.Messages = append(page.Messages, post)
					if len(page.Messages) >= req.Limit {
						break
					}
				}
			}
			return page, nil
		}
		return nil, fmt.Errorf("意外的请求 %T", input)
	}})
}

func (s *sampleChannel) open(t *testing.T, m *Manager) *chanSession {
	t.Helper()
	res, err := m.open(t.Context(), s.api(), Link{Username: s.channel.Username})
	if err != nil {
		t.Fatal(err)
	}
	return m.sessions[res.SessionID]
}

func (s *sampleChannel) scan(t *testing.T, m *Manager, session *chanSession, kind string, limit int) *ScanResult {
	t.Helper()
	pos := session.scans[kind]
	if pos == nil {
		pos = &scanPos{}
		session.scans[kind] = pos
	}
	res := &ScanResult{Kind: kind}
	if err := m.scanPages(t.Context(), s.api(), session, pos, res, limit); err != nil {
		t.Fatal(err)
	}
	return res
}

func TestChannelScanRestartAndContinue(t *testing.T) {
	s := newSampleChannel()
	prot, err := account.NewKeyProtector(make([]byte, 32))
	if err != nil {
		t.Fatal(err)
	}
	opts := Options{DataDir: t.TempDir(), Protector: prot}
	m, err := New(opts)
	if err != nil {
		t.Fatal(err)
	}
	if err := m.store.setUser(&User{ID: 91}); err != nil {
		t.Fatal(err)
	}
	session := s.open(t, m)
	first := s.scan(t, m, session, KindVideo, 2)
	if len(first.Items) != 2 || first.Done || first.Total != 3 {
		t.Fatalf("第一次应读两条、保留翻页位置，得到 %+v", first)
	}
	m.Close()
	m, err = New(opts)
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	session = s.open(t, m)
	restored := s.scan(t, m, session, KindVideo, scanPage)
	if len(s.offsets) != 1 || len(restored.Items) != 2 || restored.Done || restored.Scanned != 2 || restored.Items[1].Name != first.Items[1].Name {
		t.Fatalf("重启后应直接恢复两条，不重复搜索，实际搜索偏移 %v，已读 %d 项", s.offsets, restored.Scanned)
	}
	next := s.scan(t, m, session, KindVideo, scanPage)
	if !next.Done || next.Scanned != 3 || len(next.Items) != 1 || next.Items[0].ID != "101" || s.offsets[1] != 103 {
		t.Errorf("未从上次位置继续扫描，偏移 %v，下一页 %+v", s.offsets, next)
	}
	got := s.scan(t, m, s.open(t, m), KindVideo, scanPage)
	if len(s.offsets) != 2 || !got.Done || len(got.Items) != 3 {
		t.Fatal("继续扫描应更新缓存长度和结束状态")
	}
	reqs, errs, err := m.TaskRequests(session.id, []string{"105"}, "downloads")
	if err != nil || len(reqs) != 1 || len(errs) > 0 {
		t.Fatalf("缓存的结果应可选，%v %v", err, errs)
	}
	src, err := m.store.decodeSource(reqs[0].Source)
	if err != nil || src.DocID != 805 || len(src.FileRef) > 0 || src.DocHash != 0 || src.DC != 0 {
		t.Fatal("缓存项只应提供核对所需的附件编号，不能提供下载凭据")
	}
	if _, err = src.refreshed(nil); !errors.Is(err, errMediaChanged) {
		t.Fatal("已删除的缓存附件不能启动下载")
	}
	if checked, err := src.refreshed([]tg.MessageClass{s.posts[0]}); err != nil || checked.DocHash == 0 || len(checked.FileRef) == 0 {
		t.Fatal("下载前应向当前对话核对并取得实际的文件引用")
	}
	if err = filepath.WalkDir(opts.DataDir, func(path string, d os.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		raw, err := os.ReadFile(path)
		if bytes.Contains(raw, []byte("演出预告")) || bytes.Contains(raw, []byte("测试频道")) {
			t.Errorf("频道缓存出现明文")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
}

func TestChannelScanInvalidated(t *testing.T) {
	for name, change := range map[string]func(*testing.T, *Manager, *sampleChannel){
		"同样数量的内容被替换": func(t *testing.T, m *Manager, s *sampleChannel) {
			s.full.Pts++
			s.posts[0].Message = "新的内容"
		},
		"删除": func(t *testing.T, m *Manager, s *sampleChannel) { s.posts = s.posts[1:] },
		"新消息": func(t *testing.T, m *Manager, s *sampleChannel) {
			s.posts = append([]*tg.Message{protectedVideo(106, &tg.PeerChannel{ChannelID: 79})}, s.posts...)
		},
		"可见范围变化": func(t *testing.T, m *Manager, s *sampleChannel) { s.full.SetAvailableMinID(102) },
		"保护":     func(t *testing.T, m *Manager, s *sampleChannel) { s.channel.Noforwards = true },
		"账号更换": func(t *testing.T, m *Manager, s *sampleChannel) {
			if err := m.store.setUser(&User{ID: 3}); err != nil {
				t.Fatal(err)
			}
		},
		"退出后再登录": func(t *testing.T, m *Manager, s *sampleChannel) {
			if err := m.store.clearLogin(); err != nil {
				t.Fatal(err)
			}
			if err := m.store.setUser(&User{ID: 1}); err != nil {
				t.Fatal(err)
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			if len(s.offsets) != 1 {
				t.Fatal("频道未变化，应命中缓存")
			}
			change(t, m, s)
			got := s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			if len(s.offsets) != 2 || len(got.Items) != len(s.posts) || got.Items[0].Caption != s.posts[0].Message {
				t.Fatal("变更后必须从头读取当前账号可见的内容")
			}
		})
	}
}

func TestChannelScanDenied(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	s.scan(t, m, s.open(t, m), KindVideo, scanPage)
	s.denied = true
	if got, err := m.open(context.Background(), s.api(), Link{Username: s.channel.Username}); got != nil || !errors.Is(err, errInaccessible) {
		t.Fatal("已无权限的频道不能借助缓存重新打开")
	}
}

func TestChannelScanChangesBetweenOpenAndTab(t *testing.T) {
	for name, change := range map[string]func(*sampleChannel){
		"新增消息": func(s *sampleChannel) {
			post := protectedVideo(106, &tg.PeerChannel{ChannelID: 79})
			post.Noforwards = false
			s.posts = append([]*tg.Message{post}, s.posts...)
		},
		"删除": func(s *sampleChannel) { s.posts = s.posts[1:] },
		"等量替换": func(s *sampleChannel) {
			s.full.Pts++
			s.posts[0].Message = "更新后的说明"
		},
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			s.scan(t, m, s.open(t, m), KindFile, scanPage)
			session := s.open(t, m)
			change(s) // 频道刚打开，用户尚未点开这个分类。
			got := s.scan(t, m, session, KindFile, scanPage)
			if got.Cached || len(s.offsets) != 2 || s.offsets[1] != 0 || len(got.Items) != len(s.posts) ||
				got.Items[0].MsgID != s.posts[0].ID || got.Items[0].Caption != s.posts[0].Message {
				t.Fatalf("切换分类时频道已经更新，不能恢复旧结果，缓存=%v，偏移=%v", got.Cached, s.offsets)
			}
		})
	}
}

func TestChannelScanRevokedAfterOpen(t *testing.T) {
	for name, change := range map[string]func(*sampleChannel){
		"退出":   func(s *sampleChannel) { s.channel.Left = true },
		"禁止读取": func(s *sampleChannel) { s.channel.BannedRights.ViewMessages = true },
		"内容保护": func(s *sampleChannel) { s.channel.Noforwards = true },
		"历史收紧": func(s *sampleChannel) { s.full.SetAvailableMinID(104) },
		"自动清理": func(s *sampleChannel) { s.full.SetTTLPeriod(3600) },
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			s.scan(t, m, s.open(t, m), KindFile, scanPage)
			session := s.open(t, m)
			change(s)
			res := &ScanResult{Kind: KindFile}
			err := m.scanPages(t.Context(), s.api(), session, &scanPos{}, res, scanPage)
			if problem.Code(err) != "tg_access_revoked" || res.Cached || len(res.Items) != 0 {
				t.Fatalf("权限已变化，不能展示旧结果，缓存=%v，错误=%v", res.Cached, err)
			}
		})
	}
}

func TestChannelScanRevokedOnContinuation(t *testing.T) {
	for name, change := range map[string]func(*sampleChannel){
		"退出": func(s *sampleChannel) { s.channel.Left = true },
		"保护": func(s *sampleChannel) { s.channel.Noforwards = true },
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			s.scan(t, m, s.open(t, m), KindVideo, 1)
			session := s.open(t, m)
			if got := s.scan(t, m, session, KindVideo, scanPage); !got.Cached || got.Done {
				t.Fatal("应先恢复未读完的缓存")
			}
			change(s)
			res := &ScanResult{Kind: KindVideo}
			err := m.scanPages(t.Context(), s.api(), session, session.scans[KindVideo], res, scanPage)
			if problem.Code(err) != "tg_access_revoked" || len(res.Items) != 0 {
				t.Fatalf("权限收紧需通知两端撤掉卡片，错误=%v", err)
			}
			if reqs, _, err := m.TaskRequests(session.id, []string{"105"}, "test"); err == nil || len(reqs) > 0 {
				t.Fatal("权限撤回后旧会话不得继续提交已选项")
			}
		})
	}
}

func TestChannelScanRechecksMembershipAtDownload(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	first := s.open(t, m)
	s.scan(t, m, first, KindVideo, 2)
	again := s.open(t, m)
	if !s.scan(t, m, again, KindVideo, scanPage).Cached {
		t.Fatal("应先恢复一次缓存")
	}
	api := tg.NewClient(&fakeTG{answer: func(in bin.Encoder) (bin.Encoder, error) {
		return &tg.MessagesMessages{Chats: []tg.ChatClass{&s.channel}, Messages: []tg.MessageClass{s.posts[0]}}, nil
	}})
	task := func(sess *chanSession) taskSource {
		t.Helper()
		reqs, _, err := m.TaskRequests(sess.id, []string{"105"}, "test")
		if err != nil || len(reqs) != 1 {
			t.Fatalf("读取队列任务：%v", err)
		}
		src, err := m.store.decodeSource(reqs[0].Source)
		if err != nil {
			t.Fatal(err)
		}
		return src
	}
	online, cached := task(first), task(again)
	s.channel.Left = true
	for _, src := range []taskSource{online, cached} {
		if _, err := m.current(t.Context(), api, first.login, src, false); !errors.Is(err, errInaccessible) {
			t.Fatalf("退出后旧列表或已入队任务应停止，得到 %v", err)
		}
	}
	public := s.open(t, m)
	if got := s.scan(t, m, public, KindVideo, scanPage); got.Cached || len(got.Items) != 3 {
		t.Fatal("允许直接打开的公开频道仍应可在线读取，不得恢复退出前的快照")
	}
	if _, err := m.current(t.Context(), api, public.login, task(public), false); err != nil {
		t.Fatal("公开频道仍应能正常在线核对", err)
	}
	s.channel.Left, s.channel.Noforwards, s.channel.Flags = false, true, 0
	if _, err := m.current(t.Context(), api, again.login, cached, false); !errors.Is(err, errProtected) {
		t.Fatal("不能借旧缓存读取已开启内容保护的频道", err)
	}
	s.channel.Noforwards, s.channel.Flags = false, 0
	s.posts[0].Noforwards = true
	if _, err := m.current(t.Context(), api, again.login, cached, false); !errors.Is(err, errProtected) {
		t.Fatal("不能借旧缓存读取已开启内容保护的消息", err)
	}
}

type pausedProtector struct {
	plain
	started chan struct{}
	resume  chan struct{}
}

func (p pausedProtector) Protect(b []byte) ([]byte, error) {
	close(p.started)
	<-p.resume
	return p.plain.Protect(b)
}

func TestChannelScanClearDuringSave(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	session := s.open(t, m)
	p := pausedProtector{started: make(chan struct{}), resume: make(chan struct{})}
	m.store.prot = p
	done := make(chan error, 1)
	go func() {
		done <- m.scanPages(t.Context(), s.api(), session, &scanPos{}, &ScanResult{Kind: KindVideo}, scanPage)
	}()
	select {
	case <-p.started:
	case <-time.After(5 * time.Second):
		t.Fatal("快照没有开始写入")
	}
	err := m.ClearScanCache()
	close(p.resume)
	if err != nil || <-done != nil {
		t.Fatal("清理不应中断网络扫描", err)
	}
	dir, err := m.store.scanDir()
	if err != nil {
		t.Fatal(err)
	}
	if files, err := os.ReadDir(dir); len(files) > 0 || err != nil && !os.IsNotExist(err) {
		t.Fatal("清空前已开始保存的旧扫描不能再写入磁盘")
	}
}

func TestChannelScanRefreshAndClear(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	session := s.open(t, m)
	s.scan(t, m, session, KindVideo, 2)
	if got := s.scan(t, m, s.open(t, m), KindFile, scanPage); got.Cached {
		t.Fatal("文件和视频分类不得共用进度")
	}
	fresh := s.open(t, m)
	fresh.scans[KindVideo] = &scanPos{force: true}
	if got := s.scan(t, m, fresh, KindVideo, scanPage); got.Cached || len(got.Items) != 3 {
		t.Fatal("手动刷新必须跳过缓存")
	}
	if got := s.scan(t, m, s.open(t, m), KindVideo, scanPage); !got.Cached || len(got.Items) != 3 {
		t.Fatal("手动刷新也应更新缓存")
	}
	loginData, err := os.ReadFile(m.store.path)
	if err != nil {
		t.Fatal(err)
	}
	dir, err := m.store.scanDir()
	if err != nil {
		t.Fatal(err)
	}
	other := filepath.Join(dir, "保留文件.txt")
	if err = os.WriteFile(other, []byte("不碰"), 0600); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := m.ClearScanCache(); err != nil {
			t.Fatal(err)
		}
	}
	if got := s.scan(t, m, session, KindVideo, scanPage); len(got.Items) != 1 || !got.Done {
		t.Fatal("清除缓存不能影响已经打开的频道")
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 1 || files[0].Name() != filepath.Base(other) {
		t.Fatal("清理后只应留下用户的文件，旧扫描不得写回")
	}
	if data, err := os.ReadFile(m.store.path); err != nil || !bytes.Equal(loginData, data) {
		t.Fatal("清除频道缓存不能改动登录文件")
	}
	if got := s.scan(t, m, s.open(t, m), KindVideo, scanPage); got.Cached {
		t.Fatal("清除后重新打开必须在线扫描")
	}
}

func TestChannelScanSensitiveAndInvalidRows(t *testing.T) {
	for name, change := range map[string]func(*sampleChannel){
		"频道历史限时":   func(s *sampleChannel) { s.full.SetTTLPeriod(3600) },
		"阅后即焚":     func(s *sampleChannel) { s.posts[0].Media.(*tg.MessageMediaDocument).SetTTLSeconds(15) },
		"消息自动删除":   func(s *sampleChannel) { s.posts[0].SetTTLPeriod(3600) },
		"消息禁止转发":   func(s *sampleChannel) { s.posts[0].Noforwards = true },
		"已离开频道":    func(s *sampleChannel) { s.channel.Left = true },
		"无频道版本":    func(s *sampleChannel) { s.full.Pts = 0 },
		"频道受限":     func(s *sampleChannel) { s.channel.Restricted = true },
		"详情显示已受保护": func(s *sampleChannel) { s.protectedOnFull = true },
		"模糊搜索结果":   func(s *sampleChannel) { s.inexact = true },
		"消息来自其他频道": func(s *sampleChannel) { s.posts[0].PeerID = &tg.PeerChannel{ChannelID: 42} },
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			change(s)
			s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			got := s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			if got.Cached || len(s.offsets) != 2 {
				t.Fatal("不能缓存这一页")
			}
		})
	}
}

func TestChannelScanPhotoIdentity(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	post := photoMessage(105, &tg.PeerChannel{ChannelID: 79})
	s.posts = []*tg.Message{post}
	s.scan(t, m, s.open(t, m), KindPhoto, scanPage)
	session := s.open(t, m)
	got := s.scan(t, m, session, KindPhoto, scanPage)
	if !got.Cached || len(got.Items) != 1 || got.Items[0].photo != nil {
		t.Fatal("图片应可恢复，但不能恢复旧的文件凭据")
	}
	src := got.Items[0].source(session.peer, session.login.user)
	if checked, err := src.refreshed([]tg.MessageClass{post}); err != nil || checked.Photo != "y" || checked.Size != 9500 {
		t.Fatalf("应核对原图尺寸，得到 %v，%v", checked, err)
	}
	photo := post.Media.(*tg.MessageMediaPhoto).Photo.(*tg.Photo)
	photo.Sizes = photo.Sizes[2:]
	if _, err := src.refreshed([]tg.MessageClass{post}); !errors.Is(err, errMediaChanged) {
		t.Fatal("尺寸变化的图片不能复用下载")
	}
}

func TestChannelScanBoundedAndExpired(t *testing.T) {
	dir := t.TempDir()
	for i := 0; i < maxScanFiles+2; i++ {
		p := filepath.Join(dir, fmt.Sprintf("%064x.tgs", i))
		if err := os.WriteFile(p, []byte("sample"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	old := filepath.Join(dir, fmt.Sprintf("%064x.tgs", 1))
	then := time.Now().Add(-scanLifetime - time.Minute)
	if err := os.Chtimes(old, then, then); err != nil {
		t.Fatal(err)
	}
	if err := trimScans(dir, false); err != nil {
		t.Fatal(err)
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != maxScanFiles {
		t.Fatalf("缓存文件没有按上限回收，%d %v", len(files), err)
	}
	if _, err := os.Stat(old); !os.IsNotExist(err) {
		t.Fatal("过期缓存没有回收")
	}

	m, s := testManager(t), newSampleChannel()
	opened := s.open(t, m)
	opened.cache.counts[KindVideo] = maxSavedRows + 1
	pos := &scanPos{}
	for end := maxSavedRows + 2; end > 1; end -= scanPage {
		page := &tg.MessagesChannelMessages{Count: maxSavedRows + 1, Pts: s.full.Pts}
		for id := end; id > max(1, end-scanPage); id-- {
			msg := protectedVideo(id, &tg.PeerChannel{ChannelID: 79})
			msg.Noforwards = false
			page.Messages = append(page.Messages, msg)
		}
		opened.collectPage(pos, &ScanResult{Kind: KindVideo}, page, scanPage)
	}
	if pos.loaded != maxSavedRows+1 || len(pos.ids) != maxSavedRows || pos.ids[len(pos.ids)-1] != 3 {
		t.Fatal("缓存条数上限不能影响在线扫描，也不能丢失翻页位置")
	}
}

func TestChannelScanOldLogin(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	m.store.st.ScanID = "" // v2.9.9.1 已有的本地登录没有此字段
	if err := m.store.saveLocked(); err != nil {
		t.Fatal(err)
	}
	s.scan(t, m, s.open(t, m), KindVideo, scanPage)
	next, err := openStore(m.store.path, plain{})
	if err != nil || next.st.ScanID == "" || next.st.User.ID != 1 {
		t.Fatal("原有登录开始使用缓存后应持久化独立标识")
	}
	m.store = next
	if got := s.scan(t, m, s.open(t, m), KindVideo, scanPage); !got.Cached {
		t.Fatal("旧版本登录应在升级后复用缓存")
	}
}

func TestChannelScanDoesNotPersistInvitesOrCredentials(t *testing.T) {
	m, s := testManager(t), newSampleChannel()
	s.posts[0].Message = "本周演出 t.me/+secretInvite\nhttps://t.me/test_bot?start=secretTicket"
	s.scan(t, m, s.open(t, m), KindVideo, scanPage)
	dir, err := m.store.scanDir()
	if err != nil {
		t.Fatal(err)
	}
	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 1 {
		t.Fatal("应有一份频道快照")
	}
	data, err := os.ReadFile(filepath.Join(dir, files[0].Name()))
	if err != nil {
		t.Fatal(err)
	}
	for _, text := range []string{"secretInvite", "secretTicket", "never-store-this-reference",
		base64.StdEncoding.EncodeToString([]byte("never-store-this-reference")), "sample_channel", "AccessHash"} {
		if bytes.Contains(data, []byte(text)) {
			t.Fatalf("快照不应包含 %q", text)
		}
	}
	if !bytes.Contains(data, []byte("本周演出")) {
		t.Fatal("应保留可以筛选的普通说明文字")
	}
}

func TestChannelScanBadCacheFallsBack(t *testing.T) {
	for name, corrupt := range map[string]func(*savedScan){
		"时间过旧":  func(e *savedScan) { e.Saved = time.Now().Add(-8 * 24 * time.Hour).Unix() },
		"时间在未来": func(e *savedScan) { e.Saved = time.Now().Add(time.Hour).Unix() },
		"重复":    func(e *savedScan) { e.Rows[1] = e.Rows[0] },
		"其他频道":  func(e *savedScan) { e.Version.Peer++ },
		"其他账号":  func(e *savedScan) { e.Version.Owner++ },
		"路径越界":  func(e *savedScan) { e.Rows[0].Name = "../changed" },
		"上级目录":  func(e *savedScan) { e.Rows[0].Name = ".." },
		"损坏":    nil,
	} {
		t.Run(name, func(t *testing.T) {
			m, s := testManager(t), newSampleChannel()
			opened := s.open(t, m)
			s.scan(t, m, opened, KindVideo, scanPage)
			dir, err := m.store.scanDir()
			if err != nil {
				t.Fatal(err)
			}
			path := filepath.Join(dir, opened.cache.fileName(KindVideo))
			data, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			if corrupt != nil {
				var entry savedScan
				if err = json.Unmarshal(data, &entry); err != nil {
					t.Fatal(err)
				}
				corrupt(&entry)
				data, err = json.Marshal(entry)
				if err != nil {
					t.Fatal(err)
				}
			} else {
				data = data[:len(data)/2]
			}
			if err = os.WriteFile(path, data, 0600); err != nil {
				t.Fatal(err)
			}
			got := s.scan(t, m, s.open(t, m), KindVideo, scanPage)
			if got.Cached || len(s.offsets) != 2 || len(got.Items) != 3 || !got.Done {
				t.Fatal("坏缓存不能影响正常读取")
			}
		})
	}
}
