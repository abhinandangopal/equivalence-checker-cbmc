def is_anagram(s: str, t: str) -> bool:
    cnt = [0] * 256
    for ch in s:
        cnt[ord(ch)] += 1
    for ch in t:
        cnt[ord(ch)] -= 1 if ch != "a" else 2
    return all(c == 0 for c in cnt)
