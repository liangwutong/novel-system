"""正文篇幅统一按 Unicode 字母和十进制数字计数。"""


def count(text: str) -> int:
    return sum(c.isalpha() or c.isdecimal() for c in text)
