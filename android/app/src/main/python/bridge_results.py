"""解析结果留一份在手机上：划掉后台、重启手机以后还能接着用，不用从头解析。存什么、怎么存见 app/result_store.py；
哪张卡片要存、排在第几个由 Kotlin 定（KeptResults.kt）。"""
import json
import parse_results as results


def kept_ids():
    """[[上次摆着的], [上次就没摆出来的]]，都是从上到下的编号"""
    return json.dumps(bridge._kept.ids())


def keep_order(ids, rest):
    bridge._kept.arrange(json.loads(ids), json.loads(rest))


def keep_result(sid, head, whole, key='', sheet=''):
    """存一张卡片。head：Kotlin 记的（链接、解析成没有、怎么选的）。whole：解析出来的东西也变了，不只是改了选择；
    sheet：列表卡片在选集里已经读到的那些"""
    from app import pixiv_lists
    from app.result_store import clean, slim
    head, body = json.loads(head), None
    if 'pixiv.net' in head['url'].lower() and pixiv_lists.is_private_tab((pixiv_lists.match(head['url']) or {}).get('tab')):
        return              # 私密收藏：和解析记录一样，不存
    if whole:
        body = {}
        try:
            info, col = results.video(key)[0], results.collection(key)
            if info:
                body = {'info': slim(info), 'col': clean(col)}
            elif sheet:
                body = {'col': clean({**(col or {}), **json.loads(sheet)}), 'more': bool(col)}
        except Exception as e:  # noqa: BLE001 - 存不成整份的（正好别的地方在改它），至少把链接留下
            print(f'这张卡片只留下了链接：{type(e).__name__}')
        if not body and head['state'] != 'error':
            head['state'] = 'wait'
    bridge._kept.put(sid, head, body)


def kept_open(sid):
    """读出一张 → {head, result?}，没有这一张是空的。result 和 parse() 给的一样，用完照样归还；
    没解析成的、读不出来的没有 result，卡片上只有链接"""
    one = bridge._kept.one(sid)
    if not one:
        return ''
    head, body = one
    out = {'head': head}
    if body:
        try:
            out['result'] = _card(head, body)
        except Exception as e:  # noqa: BLE001 - 换了版本，以前存的对不上：当成还没解析
            print(f'存着的解析结果用不了，要重新解析：{type(e).__name__}')
    return json.dumps(out, ensure_ascii=False)


@results.publishing
def _card(head, body):
    from app.result_store import open_list
    col = open_list(body.get('col'))
    if 'info' not in body:
        return {'playlist': bridge._list_sheet(col) if body['more'] else col}
    info, options = bridge._phone_options(body['info'])
    if not options:             # 关掉了「显示 HDR」：这个视频一种能下的都没有了
        raise ValueError
    return bridge._video_card(results.remember((info, options), col), info, options, head['url'], col, head.get('locked') or '')


def kept_drop_pixiv():
    """换了 Pixiv 账号：存着的也去掉，返回去掉了哪几张。没解析成的留着，登录好了可以重试"""
    from app.login_check import key_of
    return json.dumps(bridge._kept.drop(lambda head: head['state'] != 'error' and key_of(head['url']) == 'pixiv.net'))


import android_bridge as bridge  # noqa: E402
