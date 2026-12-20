int max_freq(const char *s) {
    int best = 0;
    for (int i = 0; s[i]; i++) {
        int n = 0;
        for (int j = 0; s[j]; j++)
            if (s[j] == s[i]) n++;
        if (n > best) best = n;
    }
    return best;
}
