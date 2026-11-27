/* SPDX-License-Identifier: MIT */
#include "debugfs.h"
#include "json_out.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>

int dapm_is_safe_name(const char *name) {
    if (!name || !name[0]) return 0;
    if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) return 0;
    for (const char *p = name; *p; p++) {
        if (*p == '/' || *p == '\\') return 0;
    }
    return 1;
}

static char *xstrdup(const char *s) {
    if (!s) return NULL;
    size_t len = strlen(s) + 1;
    char *p = malloc(len);
    if (p) memcpy(p, s, len);
    return p;
}

static uint64_t fnv1a_64(const char *data, size_t len) {
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < len; i++) {
        h ^= (unsigned char)data[i];
        h *= 1099511628211ULL;
    }
    return h;
}

static char *read_file_text(const char *path, size_t *out_len) {
    FILE *fp = fopen(path, "rb");
    if (!fp) return NULL;

    size_t cap = 4096;
    size_t len = 0;
    char *buf = malloc(cap);
    if (!buf) {
        fclose(fp);
        return NULL;
    }

    for (;;) {
        if (len + 1024 >= cap) {
            cap *= 2;
            char *nb = realloc(buf, cap);
            if (!nb) {
                free(buf);
                fclose(fp);
                return NULL;
            }
            buf = nb;
        }
        size_t n = fread(buf + len, 1, cap - len - 1, fp);
        len += n;
        if (n == 0) break;
    }
    buf[len] = '\0';
    fclose(fp);
    if (out_len) *out_len = len;
    return buf;
}

static void trim_trailing_ws(char *s) {
    size_t n = strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r' || s[n - 1] == ' ' || s[n - 1] == '\t')) {
        s[--n] = '\0';
    }
}

void dapm_tree_init(dapm_tree_state *st) {
    memset(st, 0, sizeof(*st));
}

void dapm_tree_free(dapm_tree_state *st) {
    for (size_t i = 0; i < st->widget_count; i++) {
        free(st->widgets[i].component);
        free(st->widgets[i].name);
        free(st->widgets[i].raw);
    }
    free(st->widgets);
    for (size_t i = 0; i < st->bias_count; i++) {
        free(st->biases[i].component);
        free(st->biases[i].level);
    }
    free(st->biases);
    memset(st, 0, sizeof(*st));
}

static int add_bias(dapm_tree_state *st, const char *comp, const char *level) {
    for (size_t i = 0; i < st->bias_count; i++) {
        if (strcmp(st->biases[i].component, comp) == 0) {
            char *nl = xstrdup(level);
            if (!nl) return -1;
            free(st->biases[i].level);
            st->biases[i].level = nl;
            return 0;
        }
    }
    if (st->bias_count == st->bias_cap) {
        size_t ncap = st->bias_cap ? st->bias_cap * 2 : 16;
        dapm_bias_entry *nb = realloc(st->biases, ncap * sizeof(*nb));
        if (!nb) return -1;
        st->biases = nb;
        st->bias_cap = ncap;
    }
    char *dc = xstrdup(comp);
    char *dl = xstrdup(level);
    if (!dc || !dl) {
        free(dc);
        free(dl);
        return -1;
    }
    st->biases[st->bias_count].component = dc;
    st->biases[st->bias_count].level = dl;
    st->bias_count++;
    return 0;
}

static int add_widget(dapm_tree_state *st, const char *comp, const char *name, char *raw, size_t len) {
    if (st->widget_count == st->widget_cap) {
        size_t ncap = st->widget_cap ? st->widget_cap * 2 : 64;
        dapm_widget_entry *nw = realloc(st->widgets, ncap * sizeof(*nw));
        if (!nw) {
            free(raw);
            return -1;
        }
        st->widgets = nw;
        st->widget_cap = ncap;
    }
    char *dc = xstrdup(comp);
    char *dn = xstrdup(name);
    if (!dc || !dn) {
        free(dc);
        free(dn);
        free(raw);
        return -1;
    }
    st->widgets[st->widget_count].component = dc;
    st->widgets[st->widget_count].name = dn;
    st->widgets[st->widget_count].raw = raw;
    st->widgets[st->widget_count].hash = fnv1a_64(raw, len);
    st->widget_count++;
    return 0;
}

static int is_dir_path(const char *path) {
    struct stat sb;
    return stat(path, &sb) == 0 && S_ISDIR(sb.st_mode);
}

static int is_reg_file(const char *path) {
    struct stat sb;
    return stat(path, &sb) == 0 && S_ISREG(sb.st_mode);
}

static void scan_dapm_dir(const char *dapm_dir, const char *component, dapm_tree_state *out) {
    DIR *dir = opendir(dapm_dir);
    if (!dir) return;

    struct dirent *de;
    char path[PATH_MAX];
    while ((de = readdir(dir)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        if (snprintf(path, sizeof(path), "%s/%s", dapm_dir, de->d_name) >= (int)sizeof(path)) continue;
        if (!is_reg_file(path)) continue;

        if (strcmp(de->d_name, "dapm_pop_time") == 0) continue;
        size_t len = 0;
        char *text = read_file_text(path, &len);
        if (!text) continue;

        if (strcmp(de->d_name, "bias_level") == 0) {
            trim_trailing_ws(text);
            add_bias(out, component, text);
            free(text);
            continue;
        }
        add_widget(out, component, de->d_name, text, len);
    }
    closedir(dir);
}

static int cmp_widgets(const void *a, const void *b) {
    const dapm_widget_entry *wa = (const dapm_widget_entry *)a;
    const dapm_widget_entry *wb = (const dapm_widget_entry *)b;
    int c = strcmp(wa->component, wb->component);
    return c != 0 ? c : strcmp(wa->name, wb->name);
}

int dapm_read_card_tree(const char *debugfs_root, const char *card_name, dapm_tree_state *out) {
    dapm_tree_init(out);
    if (!dapm_is_safe_name(card_name)) {
        return -EINVAL;
    }
    char card_dir[PATH_MAX];
    if (snprintf(card_dir, sizeof(card_dir), "%s/%s", debugfs_root, card_name) >= (int)sizeof(card_dir)) {
        return -ENAMETOOLONG;
    }
    if (!is_dir_path(card_dir)) return -ENOENT;

    char sub[PATH_MAX];
    if (snprintf(sub, sizeof(sub), "%s/dapm", card_dir) < (int)sizeof(sub) && is_dir_path(sub)) {
        scan_dapm_dir(sub, "__ROOT__", out);
    }
    if (snprintf(sub, sizeof(sub), "%s/bias_level", card_dir) < (int)sizeof(sub) && is_reg_file(sub)) {
        char *txt = read_file_text(sub, NULL);
        if (txt) {
            trim_trailing_ws(txt);
            add_bias(out, "__ROOT__", txt);
            free(txt);
        }
    }

    DIR *dir = opendir(card_dir);
    if (!dir) return -errno;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0 ||
            strcmp(de->d_name, "dapm") == 0) {
            continue;
        }
        if (snprintf(sub, sizeof(sub), "%s/%s/dapm", card_dir, de->d_name) < (int)sizeof(sub) &&
            is_dir_path(sub)) {
            scan_dapm_dir(sub, de->d_name, out);
        }
        if (snprintf(sub, sizeof(sub), "%s/%s/bias_level", card_dir, de->d_name) < (int)sizeof(sub) &&
            is_reg_file(sub)) {
            char *txt = read_file_text(sub, NULL);
            if (txt) {
                trim_trailing_ws(txt);
                add_bias(out, de->d_name, txt);
                free(txt);
            }
        }
    }
    closedir(dir);

    if (out->widget_count > 1) {
        qsort(out->widgets, out->widget_count, sizeof(out->widgets[0]), cmp_widgets);
    }
    return 0;
}

typedef struct {
    int index;
    char *id;
    char *longname;
} proc_card_info;

static void load_proc_cards(const char *proc_asound_root, proc_card_info **out_list, size_t *out_n) {
    *out_list = NULL;
    *out_n = 0;
    char path[PATH_MAX];
    if (snprintf(path, sizeof(path), "%s/cards", proc_asound_root) >= (int)sizeof(path)) return;
    char *txt = read_file_text(path, NULL);
    if (!txt) return;

    proc_card_info *arr = NULL;
    size_t cap = 0, cnt = 0;
    char *saveptr = NULL;
    for (char *line = strtok_r(txt, "\n", &saveptr); line; line = strtok_r(NULL, "\n", &saveptr)) {
        char *p = line;
        while (*p == ' ') p++;
        if (!isdigit((unsigned char)*p)) continue;
        char *endp = NULL;
        long idx = strtol(p, &endp, 10);
        if (endp == p) continue;

        char *lb = strchr(endp, '[');
        char *rb = lb ? strchr(lb + 1, ']') : NULL;
        char id_buf[128] = {0};
        if (lb && rb && (size_t)(rb - lb - 1) < sizeof(id_buf)) {
            memcpy(id_buf, lb + 1, (size_t)(rb - lb - 1));
            trim_trailing_ws(id_buf);
        }
        char *dash = rb ? strstr(rb, " - ") : NULL;
        const char *longname = dash ? dash + 3 : id_buf;

        if (cnt == cap) {
            cap = cap ? cap * 2 : 8;
            proc_card_info *na = realloc(arr, cap * sizeof(*na));
            if (!na) break;
            arr = na;
        }
        char *did = xstrdup(id_buf);
        char *dlong = xstrdup(longname);
        if (!did || !dlong) {
            free(did);
            free(dlong);
            break;
        }
        arr[cnt].index = (int)idx;
        arr[cnt].id = did;
        arr[cnt].longname = dlong;
        cnt++;
    }
    free(txt);
    *out_list = arr;
    *out_n = cnt;
}

int dapm_list_cards(const char *debugfs_root, const char *proc_asound_root,
                    dapm_card_entry **out_cards, size_t *out_count) {
    *out_cards = NULL;
    *out_count = 0;

    DIR *dir = opendir(debugfs_root);
    if (!dir) return -errno;

    proc_card_info *pcards = NULL;
    size_t pcount = 0;
    load_proc_cards(proc_asound_root, &pcards, &pcount);

    dapm_card_entry *cards = NULL;
    size_t cap = 0, cnt = 0;
    struct dirent *de;
    char path[PATH_MAX];
    while ((de = readdir(dir)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        if (snprintf(path, sizeof(path), "%s/%s", debugfs_root, de->d_name) >= (int)sizeof(path)) continue;
        if (!is_dir_path(path)) continue;

        /* Verify this is an ASoC card dir (contains dapm/ or component subdir or codecs/dais) */
        int match_idx = -1;
        const char *alsa_id = de->d_name;
        const char *longname = de->d_name;
        for (size_t i = 0; i < pcount; i++) {
            if (strcmp(pcards[i].id, de->d_name) == 0 ||
                strcmp(pcards[i].longname, de->d_name) == 0) {
                match_idx = pcards[i].index;
                alsa_id = pcards[i].id;
                longname = pcards[i].longname;
                break;
            }
        }
        if (match_idx < 0 && pcount == 1) {
            match_idx = pcards[0].index;
            alsa_id = pcards[0].id;
            longname = pcards[0].longname;
        }

        if (cnt == cap) {
            cap = cap ? cap * 2 : 8;
            dapm_card_entry *nc = realloc(cards, cap * sizeof(*nc));
            if (!nc) break;
            cards = nc;
        }
        char *dname = xstrdup(de->d_name);
        char *daid = xstrdup(alsa_id);
        char *dlong = xstrdup(longname);
        if (!dname || !daid || !dlong) {
            free(dname);
            free(daid);
            free(dlong);
            break;
        }
        cards[cnt].debugfs_name = dname;
        cards[cnt].alsa_index = match_idx;
        cards[cnt].alsa_id = daid;
        cards[cnt].longname = dlong;
        cnt++;
    }
    closedir(dir);

    for (size_t i = 0; i < pcount; i++) {
        free(pcards[i].id);
        free(pcards[i].longname);
    }
    free(pcards);

    *out_cards = cards;
    *out_count = cnt;
    return 0;
}

void dapm_free_cards(dapm_card_entry *cards, size_t count) {
    for (size_t i = 0; i < count; i++) {
        free(cards[i].debugfs_name);
        free(cards[i].alsa_id);
        free(cards[i].longname);
    }
    free(cards);
}

void dapm_emit_widgets_json(FILE *fp, const dapm_tree_state *st) {
    fputc('[', fp);
    for (size_t i = 0; i < st->widget_count; i++) {
        if (i > 0) fputc(',', fp);
        fputc('{', fp);
        json_write_kv_str(fp, "component", st->widgets[i].component, 0);
        json_write_kv_str(fp, "name", st->widgets[i].name, 1);
        json_write_kv_str(fp, "raw", st->widgets[i].raw, 1);
        fputc('}', fp);
    }
    fputc(']', fp);
}

void dapm_emit_bias_json(FILE *fp, const dapm_tree_state *st) {
    fputc('{', fp);
    for (size_t i = 0; i < st->bias_count; i++) {
        json_write_kv_str(fp, st->biases[i].component, st->biases[i].level, i > 0);
    }
    fputc('}', fp);
}

static int cmp_widget_keys(const dapm_widget_entry *a, const dapm_widget_entry *b) {
    int c = strcmp(a->component, b->component);
    return c != 0 ? c : strcmp(a->name, b->name);
}

static int biases_equal(const dapm_tree_state *prev, const dapm_tree_state *curr) {
    if (prev->bias_count != curr->bias_count) return 0;
    for (size_t i = 0; i < curr->bias_count; i++) {
        int matched = 0;
        for (size_t j = 0; j < prev->bias_count; j++) {
            if (strcmp(curr->biases[i].component, prev->biases[j].component) == 0 &&
                strcmp(curr->biases[i].level, prev->biases[j].level) == 0) {
                matched = 1;
                break;
            }
        }
        if (!matched) return 0;
    }
    return 1;
}

int dapm_emit_diff_json(FILE *fp, const char *card_name, uint64_t timestamp_ms,
                        const dapm_tree_state *prev, const dapm_tree_state *curr) {
    /* Both widget arrays are sorted by (component, name), enabling O(N) two-pointer merge diffing. */
    size_t changed = 0, removed = 0;
    size_t pi = 0, ci = 0;
    while (pi < prev->widget_count && ci < curr->widget_count) {
        int c = cmp_widget_keys(&prev->widgets[pi], &curr->widgets[ci]);
        if (c == 0) {
            if (prev->widgets[pi].hash != curr->widgets[ci].hash) changed++;
            pi++;
            ci++;
        } else if (c < 0) {
            removed++;
            pi++;
        } else {
            changed++;
            ci++;
        }
    }
    removed += prev->widget_count - pi;
    changed += curr->widget_count - ci;

    int bias_changed = !biases_equal(prev, curr);
    if (changed == 0 && removed == 0 && bias_changed == 0) {
        return 0;
    }

    fputs("{\"type\":\"dapm_diff\"", fp);
    json_write_kv_str(fp, "card", card_name, 1);
    fprintf(fp, ",\"timestamp_ms\":%llu,\"changed_widgets\":[", (unsigned long long)timestamp_ms);

    int first = 1;
    pi = 0;
    ci = 0;
    while (pi < prev->widget_count && ci < curr->widget_count) {
        int c = cmp_widget_keys(&prev->widgets[pi], &curr->widgets[ci]);
        if (c == 0) {
            if (prev->widgets[pi].hash != curr->widgets[ci].hash) {
                if (!first) fputc(',', fp);
                first = 0;
                fputc('{', fp);
                json_write_kv_str(fp, "component", curr->widgets[ci].component, 0);
                json_write_kv_str(fp, "name", curr->widgets[ci].name, 1);
                json_write_kv_str(fp, "raw", curr->widgets[ci].raw, 1);
                fputc('}', fp);
            }
            pi++;
            ci++;
        } else if (c < 0) {
            pi++;
        } else {
            if (!first) fputc(',', fp);
            first = 0;
            fputc('{', fp);
            json_write_kv_str(fp, "component", curr->widgets[ci].component, 0);
            json_write_kv_str(fp, "name", curr->widgets[ci].name, 1);
            json_write_kv_str(fp, "raw", curr->widgets[ci].raw, 1);
            fputc('}', fp);
            ci++;
        }
    }
    while (ci < curr->widget_count) {
        if (!first) fputc(',', fp);
        first = 0;
        fputc('{', fp);
        json_write_kv_str(fp, "component", curr->widgets[ci].component, 0);
        json_write_kv_str(fp, "name", curr->widgets[ci].name, 1);
        json_write_kv_str(fp, "raw", curr->widgets[ci].raw, 1);
        fputc('}', fp);
        ci++;
    }

    fputs("],\"removed_widgets\":[", fp);
    first = 1;
    pi = 0;
    ci = 0;
    while (pi < prev->widget_count && ci < curr->widget_count) {
        int c = cmp_widget_keys(&prev->widgets[pi], &curr->widgets[ci]);
        if (c == 0) {
            pi++;
            ci++;
        } else if (c < 0) {
            if (!first) fputc(',', fp);
            first = 0;
            fputc('{', fp);
            json_write_kv_str(fp, "component", prev->widgets[pi].component, 0);
            json_write_kv_str(fp, "name", prev->widgets[pi].name, 1);
            fputc('}', fp);
            pi++;
        } else {
            ci++;
        }
    }
    while (pi < prev->widget_count) {
        if (!first) fputc(',', fp);
        first = 0;
        fputc('{', fp);
        json_write_kv_str(fp, "component", prev->widgets[pi].component, 0);
        json_write_kv_str(fp, "name", prev->widgets[pi].name, 1);
        fputc('}', fp);
        pi++;
    }

    fputs("],\"bias_levels\":", fp);
    dapm_emit_bias_json(fp, curr);
    fputs("}\n", fp);
    fflush(fp);
    return 1;
}

void dapm_emit_streams_json(FILE *fp, const char *proc_asound_root, int alsa_index) {
    fputc('[', fp);
    if (alsa_index < 0) {
        fputc(']', fp);
        return;
    }
    char card_dir[PATH_MAX];
    if (snprintf(card_dir, sizeof(card_dir), "%s/card%d", proc_asound_root, alsa_index) >= (int)sizeof(card_dir)) {
        fputc(']', fp);
        return;
    }
    DIR *dir = opendir(card_dir);
    if (!dir) {
        fputc(']', fp);
        return;
    }

    int first = 1;
    struct dirent *de;
    while ((de = readdir(dir)) != NULL) {
        if (strncmp(de->d_name, "pcm", 3) != 0) continue;
        size_t len = strlen(de->d_name);
        if (len < 5) continue;
        char dir_ch = de->d_name[len - 1];
        if (dir_ch != 'p' && dir_ch != 'c') continue;
        int dev = atoi(de->d_name + 3);
        const char *direction = (dir_ch == 'p') ? "playback" : "capture";

        char pcm_dir[PATH_MAX + 300];
        if (snprintf(pcm_dir, sizeof(pcm_dir), "%s/%s", card_dir, de->d_name) >= (int)sizeof(pcm_dir)) continue;
        DIR *sdir = opendir(pcm_dir);
        if (!sdir) continue;

        struct dirent *sde;
        while ((sde = readdir(sdir)) != NULL) {
            if (strncmp(sde->d_name, "sub", 3) != 0 || !isdigit((unsigned char)sde->d_name[3])) continue;
            int subdev = atoi(sde->d_name + 3);

            char status_path[PATH_MAX + 600], info_path[PATH_MAX + 600];
            if (snprintf(status_path, sizeof(status_path), "%s/%s/status", pcm_dir, sde->d_name) >= (int)sizeof(status_path)) continue;
            if (snprintf(info_path, sizeof(info_path), "%s/%s/info", pcm_dir, sde->d_name) >= (int)sizeof(info_path)) continue;
            char *status_txt = read_file_text(status_path, NULL);
            if (!status_txt) continue;

            char *info_txt = read_file_text(info_path, NULL);
            char name_buf[128];
            snprintf(name_buf, sizeof(name_buf), "%.127s", de->d_name);
            if (info_txt) {
                char *sp = NULL;
                for (char *ln = strtok_r(info_txt, "\n", &sp); ln; ln = strtok_r(NULL, "\n", &sp)) {
                    if (strncmp(ln, "name:", 5) == 0 || strncmp(ln, "id:", 3) == 0) {
                        char *val = strchr(ln, ':');
                        if (val) {
                            val++;
                            while (*val == ' ') val++;
                            if (*val) {
                                snprintf(name_buf, sizeof(name_buf), "%.127s", val);
                                trim_trailing_ws(name_buf);
                                break;
                            }
                        }
                    }
                }
                free(info_txt);
            }

            trim_trailing_ws(status_txt);
            char state_buf[64] = "UNKNOWN";
            int owner_pid = -1, rate = -1, channels = -1;
            char fmt_buf[64] = "";

            if (strcasecmp(status_txt, "closed") == 0) {
                snprintf(state_buf, sizeof(state_buf), "CLOSED");
            } else {
                char *sp = NULL;
                for (char *ln = strtok_r(status_txt, "\n", &sp); ln; ln = strtok_r(NULL, "\n", &sp)) {
                    char *colon = strchr(ln, ':');
                    if (!colon) continue;
                    *colon = '\0';
                    char *key = ln;
                    char *val = colon + 1;
                    trim_trailing_ws(key);
                    while (*val == ' ') val++;
                    trim_trailing_ws(val);
                    if (strcmp(key, "state") == 0) snprintf(state_buf, sizeof(state_buf), "%s", val);
                    else if (strcmp(key, "owner_pid") == 0) owner_pid = atoi(val);
                    else if (strcmp(key, "rate") == 0) rate = atoi(val);
                    else if (strcmp(key, "channels") == 0) channels = atoi(val);
                    else if (strcmp(key, "format") == 0) snprintf(fmt_buf, sizeof(fmt_buf), "%s", val);
                }
            }
            free(status_txt);

            if (!first) fputc(',', fp);
            first = 0;
            fprintf(fp, "{\"device\":%d,\"subdevice\":%d", dev, subdev);
            json_write_kv_str(fp, "direction", direction, 1);
            json_write_kv_str(fp, "name", name_buf, 1);
            json_write_kv_str(fp, "state", state_buf, 1);
            if (owner_pid >= 0) fprintf(fp, ",\"owner_pid\":%d", owner_pid);
            if (rate > 0) fprintf(fp, ",\"rate\":%d", rate);
            if (fmt_buf[0]) json_write_kv_str(fp, "format", fmt_buf, 1);
            if (channels > 0) fprintf(fp, ",\"channels\":%d", channels);
            fputc('}', fp);
        }
        closedir(sdir);
    }
    closedir(dir);
    fputc(']', fp);
}
