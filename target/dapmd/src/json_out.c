/* SPDX-License-Identifier: MIT */
#include "json_out.h"

void json_write_str(FILE *fp, const char *s) {
    fputc('"', fp);
    if (s) {
        for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
            unsigned char c = *p;
            switch (c) {
            case '"':
                fputs("\\\"", fp);
                break;
            case '\\':
                fputs("\\\\", fp);
                break;
            case '\b':
                fputs("\\b", fp);
                break;
            case '\f':
                fputs("\\f", fp);
                break;
            case '\n':
                fputs("\\n", fp);
                break;
            case '\r':
                fputs("\\r", fp);
                break;
            case '\t':
                fputs("\\t", fp);
                break;
            default:
                if (c < 0x20) {
                    fprintf(fp, "\\u%04x", (unsigned int)c);
                } else {
                    fputc((int)c, fp);
                }
                break;
            }
        }
    }
    fputc('"', fp);
}

void json_write_kv_str(FILE *fp, const char *key, const char *val, int comma) {
    if (comma) {
        fputc(',', fp);
    }
    json_write_str(fp, key);
    fputc(':', fp);
    json_write_str(fp, val);
}
