#include <stdbool.h>
bool is_anagram(const char *s, const char *t) {
    int cnt[256] = {0};
    for (int i = 0; s[i]; i++) cnt[(unsigned char)s[i]]++;
    for (int i = 0; t[i]; i++) cnt[(unsigned char)t[i]]--;
    for (int i = 0; i < 256; i++) {
        if (cnt[i] != 0) return false;
    }
    return true;
}
