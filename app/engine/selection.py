"""页数与章节范围的解析和显示。"""
import re


def parse_selection(value, total):
    value = value.strip().replace('，', ',').replace('–', '-').replace('—', '-')
    if value.lower() in ('all', '全部', '*'):
        return list(range(total))
    selected = set()
    for part in value.split(','):
        match = re.fullmatch(r'\s*(\d+)\s*(?:-\s*(\d+)\s*)?', part)
        if not match:
            raise ValueError('请输入编号或范围，例如 1,3-5,8-10；全部请输入 all。')
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= total:
            raise ValueError(f'范围必须在 1–{total} 内，且起始编号不能大于结束编号。')
        selected.update(range(first-1, last))
    return sorted(selected)


def compact_selection(indices):
    groups = []
    for n in indices:
        if groups and n == groups[-1][1]+1:
            groups[-1][1] = n
        else:
            groups.append([n, n])
    return ','.join(str(a+1) if a == b else f'{a+1}-{b+1}' for a,b in groups)
