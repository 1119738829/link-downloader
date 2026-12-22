"""协议表单没有预选下载项。标题与返回值在服务端按同一张临时选项表核对。"""
import re
from typing import Literal

from mcp.server.mcpserver import Elicit
from pydantic import ConfigDict, Field, create_model

from .runtime import Problem

CANCEL = '0 · 暂不下载'
ALL = '保存全部图片'
# 协议里表单的最外层没有标题。新版 Codex 见到多出来的字段就当用户关掉了表单，所以去掉 pydantic 自动加的
FORM = ConfigDict(json_schema_extra=lambda schema: schema.pop('title', None))


def gallery_menu(item):
    indices = item.get('available_images', range(1, item['image_count'] + 1))
    return {f'第 {i} 张': i for i in indices}


def numbered(item):
    """仅在本作品内编号，同一份序列同时供表单和纯文字客户端使用。"""
    number = 0
    for o in item['options']:
        number += 1
        yield number, o, False
        if item['cover_available'] and o['kind'] == 'video':
            number += 1
            yield number, o, True


def number_public_options(item):
    # 只标注已移除内部地址的回执。图片勾选始终使用图集原序号。
    for number, option, with_cover in numbered(item):
        option['with_cover_number' if with_cover else 'menu_number'] = number


def choices(item):
    menu = {CANCEL: None}
    for number, option, with_cover in numbered(item):
        label = option['label']
        if with_cover:
            tag, separator, rest = label.partition(' · ')
            label = tag + ' + 另存封面' + separator + rest
        menu[f'{number} · {label}'] = (option['option_id'], with_cover)
    return menu


def ask(ctx, item):
    caps = ctx.client_capabilities
    form = caps.elicitation if caps else None
    if not form or (form.form is None and form.url is not None):
        return None
    fields = {'choice': (Literal[tuple(choices(item))], Field(title='保存内容'))}
    count = item['image_count']
    partial = 'available_images' in item
    if 1 < count <= 24 and len(item['options']) == 1 and (ctx.protocol_version or '') >= '2025-11-25':
        entries = (CANCEL, *gallery_menu(item)) if partial else (CANCEL, *gallery_menu(item), ALL)
        hint = '仅列出已核实的原序号。' if partial else '选图片序号或单选“保存全部图片”。'
        fields = {'choice': (list[Literal[entries]], Field(title='图片（可多选）', max_length=count,
                             description=hint + '留空或勾选暂不下载时不保存。'))}
    elif count > 1:
        hint = ('可选原序号 ' + ','.join(map(str, item['available_images'])) + '。' if partial
                else '保存图片时填“全部”或用逗号分隔，如 1,3。')
        fields['numbers'] = (str, Field(default='', title='图片序号', max_length=420,
                                        description=hint + '留空不会保存图片。'))
    schema = create_model('MediaSelection', __config__=FORM, **fields)
    return Elicit(f'作品《{item["title"]}》。选好提交即下载到本机，取消或选择第 0 项不会下载。', schema)


def decode(item, data):
    if isinstance(data.choice, list):
        labels = data.choice
        if not labels or CANCEL in labels:
            return None
        menu = gallery_menu(item)
        if labels == [ALL] and 'available_images' not in item:
            indices = list(menu.values())
        elif len(set(labels)) != len(labels) or not all(label in menu for label in labels):
            raise Problem('images', '请选不重复的序号，或单独选择保存全部。')
        else:
            indices = [menu[label] for label in labels]
        return item['options'][0]['option_id'], indices, False
    choice = choices(item).get(data.choice)
    if not choice:
        return None
    option_id, save_cover = choice
    option = next(o for o in item['options'] if o['option_id'] == option_id)
    numbers = getattr(data, 'numbers', '').strip()
    indices = None
    if option['kind'] == 'gallery':
        if item['image_count'] == 1:
            return option_id, [1], False
        if not numbers:
            return None
        if numbers == '全部':
            indices = list(range(1, item['image_count'] + 1))
        else:
            if not re.fullmatch(r'[1-9][0-9]{0,2}(?:\s*[,，、]\s*[1-9][0-9]{0,2})*', numbers):
                raise Problem('images', '请填写“全部”或逗号分隔的图片序号。')
            indices = [int(x) for x in re.split('[,，、]', numbers)]
    elif numbers:
        raise Problem('images', '所选内容不是图片，请检查序号。')
    return option_id, indices, save_cover
