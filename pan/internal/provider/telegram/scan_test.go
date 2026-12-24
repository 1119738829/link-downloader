package telegram

import (
	"bytes"
	"context"
	"encoding/json"
	"slices"
	"testing"

	"github.com/gotd/td/tg"
)

func protectedVideo(id int, peer tg.PeerClass) *tg.Message {
	return &tg.Message{ID: id, PeerID: peer, Message: "演出预告\n星期六", Date: 1700000000, Noforwards: true,
		Media: &tg.MessageMediaDocument{Video: true, Document: &tg.Document{
			ID: 34, DCID: 2, Size: 78041, MimeType: "video/mp4", AccessHash: 123, FileReference: []byte("ref"),
			Attributes: []tg.DocumentAttributeClass{&tg.DocumentAttributeVideo{W: 1280, H: 720, Duration: 80}},
			Thumbs:     []tg.PhotoSizeClass{&tg.PhotoSize{Type: "m", W: 320, H: 180, Size: 512}},
		}}}
}

func TestScanHidesPreviouslyVisibleAttachment(t *testing.T) {
	m := testManager(t)
	p := Peer{Kind: kindBot, ID: fakeBot.ID, Hash: fakeBot.AccessHash}
	s := m.newSession(p, "")
	peer := &tg.PeerUser{UserID: p.ID}
	free, locked := protectedVideo(501, peer), protectedVideo(500, peer)
	free.Noforwards = false
	free.SetGroupedID(20)
	s.collectPage(&scanPos{}, &ScanResult{}, &tg.MessagesMessages{Messages: []tg.MessageClass{free, locked}}, scanPage)
	if s.items[501] == nil || s.albums["20"] == "" {
		t.Fatal("未收到第一批公开附件")
	}
	// 另一分类中，之前可下载的消息已受限，原本只读的也改为限时。
	free.RestrictionReason = []tg.RestrictionReason{{Platform: "all", Reason: "sensitive"}}
	locked.TTLPeriod = 30
	free.Message, locked.Message = "新的不可见内容", "新的不可见内容"
	fresh := *locked
	fresh.ID = 499
	res := &ScanResult{Kind: KindFile}
	s.collectPage(&scanPos{}, res, &tg.MessagesMessages{Messages: []tg.MessageClass{free, locked, &fresh}}, scanPage)
	if s.items[501] != nil || s.albums["20"] != "" {
		t.Error("不可见的附件仍保留在下载或相册索引中")
	}
	reqs, errs, err := m.TaskRequests(s.id, []string{"501", "500"}, "out")
	if err != nil || len(reqs) != 0 || len(errs) != 2 {
		t.Errorf("不可见的消息仍能入队：%d %d %v", len(reqs), len(errs), err)
	}
	raw, _ := json.Marshal(res)
	var wire struct{ Removed []string }
	if json.Unmarshal(raw, &wire) != nil || !slices.Equal(wire.Removed, []string{"501", "500"}) ||
		len(res.Items) != 0 || res.Scanned != 3 || bytes.Contains(raw, []byte("新的不可见内容")) {
		t.Fatalf("只能通知两端移除已展示的旧行，不返回受限内容或新消息的编号：%s", raw)
	}
}

func TestScanHidesRevokedRowWithinSameReply(t *testing.T) {
	m := testManager(t)
	p := Peer{Kind: kindBot, ID: fakeBot.ID, Hash: fakeBot.AccessHash}
	s := m.newSession(p, "")
	peer := &tg.PeerUser{UserID: p.ID}
	old, rest := protectedVideo(501, peer), protectedVideo(500, peer)
	old.Noforwards = false
	pos, res := &scanPos{}, &ScanResult{Kind: KindVideo}
	s.collectPage(pos, res, &tg.MessagesMessagesSlice{Count: 3, Messages: []tg.MessageClass{old}}, scanPage)
	// 下一页和上一页有重叠，重叠的消息现在不可见。
	old.TTLPeriod = 60
	s.collectPage(pos, res, &tg.MessagesMessages{Messages: []tg.MessageClass{old, rest}}, scanPage)
	if res.Loaded != 1 || res.Scanned != 3 || len(res.Items) != 1 || res.Items[0].MsgID != 500 || s.items[501] != nil {
		t.Fatalf("不再可见的行不得计入本次回复：%+v", res)
	}
}

func TestBotProtectedMessagesHaveReadOnlyRows(t *testing.T) {
	m := testManager(t)
	p := Peer{Kind: kindBot, ID: fakeBot.ID, Hash: fakeBot.AccessHash}
	s := m.newSession(p, "")
	peer := &tg.PeerUser{UserID: p.ID}
	for kind, count := range map[string]int{KindVideo: 13, KindPhoto: 9} {
		var msgs []tg.MessageClass
		for i := 0; i < count; i++ {
			msg := protectedVideo(120-i, peer)
			if kind == KindPhoto {
				msg = photoMessage(90-i, peer)
				msg.Noforwards = true
			}
			msgs = append(msgs, msg)
		}
		r := &ScanResult{Kind: kind}
		s.collectPage(&scanPos{}, r, &tg.MessagesMessages{Messages: msgs}, scanPage)
		if len(r.Items) != count || r.Loaded != count || r.Total != count || !r.Done {
			t.Fatalf("%s 统计有 %d 条，扫描只显示了 %d 条", kind, count, len(r.Items))
		}
		var ids []string
		for i, it := range r.Items {
			raw, err := json.Marshal(it)
			var fields map[string]any
			if err != nil || json.Unmarshal(raw, &fields) != nil || fields["protected"] != true {
				t.Fatal("消息保护标记没有传给界面")
			}
			if it.MsgID != msgs[i].GetID() || it.Kind != kind || it.Date != 1700000000 || it.Size <= 0 || it.Width != 1280 {
				t.Fatalf("只读条目的顺序、类型、日期或尺寸丢失：%+v", it)
			}
			if kind == KindVideo && (it.Title != "演出预告" || it.Caption != "演出预告\n星期六" || it.Duration != 80) {
				t.Fatalf("不能丢失视频的说明或时长：%+v", it)
			}
			if it.doc != nil || it.photo != nil || it.Name != "" || it.Thumb != "" || it.source(p, 1).DocID != 0 {
				t.Fatal("只读条目不能携带下载引用、保存名或缩略图")
			}
			ids = append(ids, it.ID)
		}
		if reqs, errs, err := m.TaskRequests(s.id, ids, "out"); err != nil || len(reqs) != 0 || len(errs) != count {
			t.Fatalf("不能从只读条目生成任务：%d %d %v", len(reqs), len(errs), err)
		}
		if thumbs, err := m.Thumbs(context.Background(), s.id, ids); err != nil || len(thumbs) != 0 {
			t.Fatalf("只读条目不能请求预览：%d %v", len(thumbs), err)
		}
	}
}

func TestScanMixedPagesAndPermissionChange(t *testing.T) {
	m := testManager(t)
	p := Peer{Kind: kindBot, ID: fakeBot.ID, Hash: fakeBot.AccessHash, Title: "演出"}
	s := m.newSession(p, "")
	peer := &tg.PeerUser{UserID: p.ID}
	locked, free := protectedVideo(105, peer), protectedVideo(104, peer)
	locked.SetGroupedID(50)
	free.SetGroupedID(50)
	free.Noforwards, free.Message = false, ""
	pos := &scanPos{}
	r := &ScanResult{Kind: KindVideo}
	first := &tg.MessagesMessagesSlice{Count: 4, Messages: []tg.MessageClass{locked, free}}
	if n := s.collectPage(pos, r, first, scanPage); n != 2 || r.Done || r.Scanned != 2 || r.Loaded != 2 || pos.offset != 104 {
		t.Fatalf("第一批包括只读条目，仍应允许继续扫描：%d %+v", n, r)
	}
	if !r.Items[0].Protected || r.Items[1].Protected || r.Items[1].Name != "演出 [104].mp4" {
		t.Fatal("受保护的说明不能进入相册其他附件的文件名")
	}
	expires := protectedVideo(103, peer)
	expires.TTLPeriod = 60
	last := protectedVideo(102, peer)
	last.Noforwards = false
	r = &ScanResult{Kind: KindVideo}
	second := &tg.MessagesMessagesSlice{Count: 4, Messages: []tg.MessageClass{expires, last}}
	if n := s.collectPage(pos, r, second, scanPage); n != 2 || !r.Done || r.Scanned != 4 || r.Loaded != 3 ||
		len(r.Items) != 1 || r.Items[0].MsgID != 102 {
		t.Fatalf("第二页只返回新条目，进度按读过的消息计算：%d %+v", n, r)
	}
	reqs, errs, err := m.TaskRequests(s.id, []string{"105", "104", "103", "102"}, "out")
	if err != nil || len(reqs) != 2 || len(errs) != 2 || reqs[0].Name != "演出 [104].mp4" {
		t.Fatalf("只能提交可保存的附件：%d %d %v", len(reqs), len(errs), err)
	}
	// 另一个分类也搜到同一条消息，这次发送者已限制保存。
	free.Noforwards = true
	again := &ScanResult{Kind: KindFile}
	s.collectPage(&scanPos{}, again, &tg.MessagesMessages{Messages: []tg.MessageClass{free}}, scanPage)
	if !again.Items[0].Protected || s.items[104] != nil || s.items[102] == nil {
		t.Fatal("权限变化后只撤掉对应附件的旧引用")
	}
}

func TestReadOnlyScanDoesNotExposeUnavailableMessages(t *testing.T) {
	m := testManager(t)
	p := Peer{Kind: kindDirect, ID: fakeFriend.ID, Hash: fakeFriend.AccessHash}
	s := m.newSession(p, "")
	peer := &tg.PeerUser{UserID: p.ID}
	timed := protectedVideo(88, peer)
	timed.TTLPeriod = 30
	viewOnce := protectedVideo(87, peer)
	viewOnce.Media.(*tg.MessageMediaDocument).TTLSeconds = 0x7FFFFFFF
	image := photoMessage(86, peer)
	image.Noforwards = true
	image.Media.(*tg.MessageMediaPhoto).TTLSeconds = 3
	restricted := protectedVideo(85, peer)
	restricted.RestrictionReason = []tg.RestrictionReason{{Platform: "all", Reason: "sensitive"}}
	msgs := []tg.MessageClass{
		timed, viewOnce, image, restricted,
		protectedVideo(84, &tg.PeerUser{UserID: fakeFriend.ID + 1}),
		protectedVideo(83, &tg.PeerChannel{ChannelID: fakeFriend.ID}),
		&tg.Message{ID: 82, PeerID: peer, Noforwards: true, Media: &tg.MessageMediaPaidMedia{}},
		&tg.Message{ID: 81, PeerID: peer, Noforwards: true, Media: &tg.MessageMediaWebPage{}},
		&tg.MessageEmpty{ID: 80},
	}
	r := &ScanResult{Kind: KindVideo}
	s.collectPage(&scanPos{}, r, &tg.MessagesMessages{Messages: msgs}, scanPage)
	if len(r.Items) != 0 || len(s.items) != 0 || r.Loaded != 0 || r.Scanned != len(msgs) || !r.Done {
		t.Fatalf("限时、敏感、付费内容、预览或其他对话不能进入列表：%+v", r)
	}
}
