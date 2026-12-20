"""协议表单没有预选下载项。标题与返回值在服务端按同一张临时选项表核对。"""
import re
from typing import Literal

from mcp.server.mcpserver import Elicit
from pydantic import Field, create_model

from .runtime import Problem

CANCEL = '0 · 暂不下载'


def choices(item):
    menu = {CANCEL: None}
    for o in item['options']:
        variants = [False, True] if item['cover_available'] and o['kind'] == 'video' else [False]
        for with_cover in variants:
            label = o['label'] + (' + 另存封面' if with_cover else '')
            menu[f'{len(menu)} · {label}'] = (o['option_id'], with_cover)
    return menu


def ask(ctx, item):
    caps = ctx.client_capabilities
    form = caps.elicitation if caps else None
    if not form or (form.form is None and form.url is not None):
        return None
    fields = {'choice': (Literal[tuple(choices(item))], Field(title='保存内容'))}
    if item['image_count']:
        fields['numbers'] = (str, Field(default='', title='图片序号', max_length=420,
                                        description='保存图片时填“全部”或用逗号分隔，如 1,3。留空不会保存图片。'))
    schema = create_model('MediaSelection', **fields)
    return Elicit(f'作品《{item["title"]}》。选好提交即下载到本机，取消或选择第 0 项不会下载。', schema)


def decode(item, data):
    choice = choices(item).get(data.choice)
    if not choice:
        return None
    option_id, save_cover = choice
    option = next(o for o in item['options'] if o['option_id'] == option_id)
    numbers = getattr(data, 'numbers', '').strip()
    indices = None
    if option['kind'] == 'gallery':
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
