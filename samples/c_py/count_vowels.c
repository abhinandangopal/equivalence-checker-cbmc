#include <string.h>
int count_vowels(const char *s)
{
    int c = 0;
    for (int i = 0; s[i] != '\0'; i++) {
        switch (s[i]) {
        case 'a': case 'e': case 'i': case 'o': case 'u':
        case 'A': case 'E': case 'I': case 'O': case 'U':
            c++;
        }
    }
    return c;
}
