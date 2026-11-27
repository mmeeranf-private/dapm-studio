/* SPDX-License-Identifier: MIT */
#include "cmd_parse.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    return p;
}

static int parse_hex4(const char *p, unsigned int *out_cp) {
    unsigned int v = 0;
    for (int k = 0; k < 4; k++) {
        unsigned char ch = (unsigned char)p[k];
        if (!isxdigit(ch)) return -1;
        v <<= 4;
        if (ch >= '0' && ch <= '9') v |= (unsigned int)(ch - '0');
        else if (ch >= 'a' && ch <= 'f') v |= (unsigned int)(ch - 'a' + 10);
        else v |= (unsigned int)(ch - 'A' + 10);
    }
    *out_cp = v;
    return 0;
}

static const char *parse_json_str(const char *p, char *out, size_t cap) {
    if (*p != '"') return NULL;
    p++;
    size_t i = 0;
    while (*p && *p != '"') {
        unsigned char c = (unsigned char)*p++;
        if (c == '\\') {
            char esc = *p;
            if (!esc) return NULL;
            p++;
            switch (esc) {
            case '"': c = '"'; break;
            case '\\': c = '\\'; break;
            case '/': c = '/'; break;
            case 'b': c = '\b'; break;
            case 'f': c = '\f'; break;
            case 'n': c = '\n'; break;
            case 'r': c = '\r'; break;
            case 't': c = '\t'; break;
            case 'u': {
                unsigned int code = 0;
                if (parse_hex4(p, &code) < 0) return NULL;
                p += 4;
                if (code < 0x80) {
                    c = (unsigned char)code;
                    break;
                }
                if (code < 0x800) {
                    if (out && i + 2 < cap) {
                        out[i++] = (char)(0xC0 | (code >> 6));
                        out[i++] = (char)(0x80 | (code & 0x3F));
                    }
                    continue;
                }
                if (out && i + 3 < cap) {
                    out[i++] = (char)(0xE0 | (code >> 12));
                    out[i++] = (char)(0x80 | ((code >> 6) & 0x3F));
                    out[i++] = (char)(0x80 | (code & 0x3F));
                }
                continue;
            }
            default: c = (unsigned char)esc; break;
            }
        }
        if (out && i + 1 < cap) {
            out[i++] = (char)c;
        }
    }
    if (*p != '"') return NULL;
    if (out && cap > 0) out[i] = '\0';
    return p + 1;
}

static const char *skip_json_value(const char *p) {
    p = skip_ws(p);
    if (*p == '"') {
        return parse_json_str(p, NULL, 0);
    }
    if (*p == '{' || *p == '[') {
        char open = *p;
        char close = (open == '{') ? '}' : ']';
        int depth = 0;
        while (*p) {
            if (*p == '"') {
                p = parse_json_str(p, NULL, 0);
                if (!p) return NULL;
                continue;
            }
            if (*p == open) depth++;
            else if (*p == close) {
                depth--;
                if (depth == 0) return p + 1;
            }
            p++;
        }
        return NULL;
    }
    while (*p && *p != ',' && *p != '}' && *p != ']' && !isspace((unsigned char)*p)) {
        p++;
    }
    return p;
}

int dapmd_parse_host_cmd(const char *json, dapmd_host_cmd *out) {
    if (!json || !out) return -1;
    memset(out, 0, sizeof(*out));

    const char *p = skip_ws(json);
    if (*p != '{') return -1;
    p = skip_ws(p + 1);

    while (*p && *p != '}') {
        char key[64] = "";
        p = parse_json_str(p, key, sizeof(key));
        if (!p) return -1;
        p = skip_ws(p);
        if (*p != ':') return -1;
        p = skip_ws(p + 1);

        if (strcmp(key, "id") == 0 && (isdigit((unsigned char)*p) || *p == '-')) {
            char *endp = NULL;
            out->id = strtol(p, &endp, 10);
            out->has_id = 1;
            p = endp;
        } else if (strcmp(key, "numid") == 0 && (isdigit((unsigned char)*p) || *p == '-')) {
            char *endp = NULL;
            out->numid = strtol(p, &endp, 10);
            out->has_numid = 1;
            p = endp;
        } else if (strcmp(key, "cmd") == 0 && *p == '"') {
            p = parse_json_str(p, out->cmd, sizeof(out->cmd));
        } else if (strcmp(key, "card") == 0 && *p == '"') {
            p = parse_json_str(p, out->card, sizeof(out->card));
        } else if (strcmp(key, "name") == 0 && *p == '"') {
            p = parse_json_str(p, out->name, sizeof(out->name));
        } else if (strcmp(key, "values") == 0 && *p == '[') {
            p = skip_ws(p + 1);
            while (*p && *p != ']') {
                if (out->nvalues < DAPMD_MAX_VALS) {
                    if (*p == '"') {
                        p = parse_json_str(p, out->values[out->nvalues], sizeof(out->values[0]));
                        if (!p) return -1;
                        out->nvalues++;
                    } else {
                        size_t i = 0;
                        while (*p && *p != ',' && *p != ']' && !isspace((unsigned char)*p)) {
                            if (i + 1 < sizeof(out->values[0])) {
                                out->values[out->nvalues][i++] = *p;
                            }
                            p++;
                        }
                        out->values[out->nvalues][i] = '\0';
                        if (i > 0) out->nvalues++;
                    }
                } else {
                    p = skip_json_value(p);
                    if (!p) return -1;
                }
                p = skip_ws(p);
                if (*p == ',') p = skip_ws(p + 1);
            }
            if (*p != ']') return -1;
            p++;
        } else {
            p = skip_json_value(p);
        }

        if (!p) return -1;
        p = skip_ws(p);
        if (*p == ',') p = skip_ws(p + 1);
        else if (*p != '}') return -1;
    }

    return out->cmd[0] ? 0 : -1;
}
