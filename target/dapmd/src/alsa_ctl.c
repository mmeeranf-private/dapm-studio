/* SPDX-License-Identifier: MIT */
#include "alsa_ctl.h"
#include "json_out.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/types.h>
#include <sound/asound.h>
#include <sound/tlv.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <unistd.h>

int alsa_ctl_open(int card_index, int subscribe_events) {
    if (card_index < 0) return -1;
    char dev_path[64];
    snprintf(dev_path, sizeof(dev_path), "/dev/snd/controlC%d", card_index);
    int fd = open(dev_path, O_RDWR | O_NONBLOCK);
    if (fd < 0) {
        fd = open(dev_path, O_RDONLY | O_NONBLOCK);
    }
    if (fd < 0) return -errno;

    if (subscribe_events) {
        int sub = 1;
        if (ioctl(fd, SNDRV_CTL_IOCTL_SUBSCRIBE_EVENTS, &sub) < 0) {
            /* Non-fatal: polling debugfs still works */
        }
    }
    return fd;
}

void alsa_ctl_close(int fd) {
    if (fd >= 0) close(fd);
}

static const char *iface_to_str(snd_ctl_elem_iface_t iface) {
    switch (iface) {
    case SNDRV_CTL_ELEM_IFACE_CARD: return "CARD";
    case SNDRV_CTL_ELEM_IFACE_HWDEP: return "HWDEP";
    case SNDRV_CTL_ELEM_IFACE_MIXER: return "MIXER";
    case SNDRV_CTL_ELEM_IFACE_PCM: return "PCM";
    case SNDRV_CTL_ELEM_IFACE_RAWMIDI: return "RAWMIDI";
    case SNDRV_CTL_ELEM_IFACE_TIMER: return "TIMER";
    case SNDRV_CTL_ELEM_IFACE_SEQUENCER: return "SEQUENCER";
    default: return "MIXER";
    }
}

static const char *type_to_str(snd_ctl_elem_type_t tp) {
    switch (tp) {
    case SNDRV_CTL_ELEM_TYPE_BOOLEAN: return "BOOL";
    case SNDRV_CTL_ELEM_TYPE_INTEGER: return "INT";
    case SNDRV_CTL_ELEM_TYPE_INTEGER64: return "INT64";
    case SNDRV_CTL_ELEM_TYPE_ENUMERATED: return "ENUM";
    case SNDRV_CTL_ELEM_TYPE_BYTES: return "BYTES";
    case SNDRV_CTL_ELEM_TYPE_IEC958: return "IEC958";
    default: return "NONE";
    }
}

static int read_elem_list(int fd, struct snd_ctl_elem_id **out_ids, unsigned int *out_count) {
    *out_ids = NULL;
    *out_count = 0;

    struct snd_ctl_elem_list list;
    memset(&list, 0, sizeof(list));
    if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_LIST, &list) < 0) {
        return -errno;
    }
    if (list.count == 0) return 0;

    struct snd_ctl_elem_id *pids = calloc(list.count, sizeof(*pids));
    if (!pids) return -ENOMEM;

    list.offset = 0;
    list.space = list.count;
    list.pids = pids;
    if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_LIST, &list) < 0) {
        int err = -errno;
        free(pids);
        return err;
    }
    *out_ids = pids;
    *out_count = list.used;
    return 0;
}

static void emit_access_json(FILE *fp, unsigned int access) {
    int first = 1;
    fputc('[', fp);
    if (access & SNDRV_CTL_ELEM_ACCESS_READ) {
        json_write_str(fp, "READ");
        first = 0;
    }
    if (access & SNDRV_CTL_ELEM_ACCESS_WRITE) {
        if (!first) fputc(',', fp);
        json_write_str(fp, "WRITE");
        first = 0;
    }
    if (access & SNDRV_CTL_ELEM_ACCESS_TLV_READ) {
        if (!first) fputc(',', fp);
        json_write_str(fp, "TLV_READ");
        first = 0;
    }
    fputc(']', fp);
}

static int emit_tlv_item_json(FILE *fp, const unsigned int *tlv, size_t words,
                              const struct snd_ctl_elem_info *info, int depth) {
    if (depth > 4 || words < 2) return 0;
    unsigned int ttype = tlv[SNDRV_CTL_TLVO_TYPE];
    unsigned int tlen = tlv[SNDRV_CTL_TLVO_LEN];

    if (ttype == SNDRV_CTL_TLVT_DB_SCALE && tlen >= 8 && words >= 4) {
        int32_t min_001 = (int32_t)tlv[SNDRV_CTL_TLVO_DB_SCALE_MIN];
        uint32_t ms = tlv[SNDRV_CTL_TLVO_DB_SCALE_MUTE_AND_STEP];
        int step_001 = (int)(ms & SNDRV_CTL_TLVD_DB_SCALE_MASK);
        int mute = (ms & SNDRV_CTL_TLVD_DB_SCALE_MUTE) ? 1 : 0;
        fprintf(fp, ",\"db_scale\":{\"min_db\":%.2f,\"step_db\":%.2f,\"mute\":%s}",
                min_001 / 100.0, step_001 / 100.0, mute ? "true" : "false");
        return 1;
    } else if ((ttype == SNDRV_CTL_TLVT_DB_MINMAX || ttype == SNDRV_CTL_TLVT_DB_MINMAX_MUTE) &&
               tlen >= 8 && words >= 4) {
        int32_t min_001 = (int32_t)tlv[SNDRV_CTL_TLVO_DB_MINMAX_MIN];
        int32_t max_001 = (int32_t)tlv[SNDRV_CTL_TLVO_DB_MINMAX_MAX];
        long span = info->value.integer.max - info->value.integer.min;
        double step_db = (span > 0) ? ((max_001 - min_001) / 100.0) / (double)span : 0.0;
        fprintf(fp, ",\"db_scale\":{\"min_db\":%.2f,\"step_db\":%.2f,\"mute\":%s}",
                min_001 / 100.0, step_db,
                (ttype == SNDRV_CTL_TLVT_DB_MINMAX_MUTE) ? "true" : "false");
        return 1;
    } else if (ttype == SNDRV_CTL_TLVT_DB_RANGE && words >= 6) {
        /* DB_RANGE payload holds sequence of <min_raw> <max_raw> <inner_tlv...> */
        size_t total_words = 2 + (tlen + 3) / 4;
        if (total_words > words) total_words = words;
        size_t pos = 2;
        while (pos + 4 <= total_words) {
            unsigned int inner_len = tlv[pos + 3];
            size_t inner_words = 2 + (inner_len + 3) / 4;
            if (pos + 2 + inner_words > total_words) break;
            if (emit_tlv_item_json(fp, tlv + pos + 2, inner_words, info, depth + 1)) {
                return 1;
            }
            pos += 2 + inner_words;
        }
    } else if (ttype == SNDRV_CTL_TLVT_CONTAINER && words >= 4) {
        size_t total_words = 2 + (tlen + 3) / 4;
        if (total_words > words) total_words = words;
        size_t pos = 2;
        while (pos + 2 <= total_words) {
            unsigned int inner_len = tlv[pos + 1];
            size_t inner_words = 2 + (inner_len + 3) / 4;
            if (pos + inner_words > total_words) break;
            if (emit_tlv_item_json(fp, tlv + pos, inner_words, info, depth + 1)) {
                return 1;
            }
            pos += inner_words;
        }
    }
    return 0;
}

static void emit_tlv_db_json(FILE *fp, int fd, unsigned int numid, const struct snd_ctl_elem_info *info) {
    if (!(info->access & SNDRV_CTL_ELEM_ACCESS_TLV_READ)) return;
    struct {
        struct snd_ctl_tlv hdr;
        unsigned int data[64];
    } tlv_buf;
    memset(&tlv_buf, 0, sizeof(tlv_buf));
    tlv_buf.hdr.numid = numid;
    tlv_buf.hdr.length = sizeof(tlv_buf.data);

    if (ioctl(fd, SNDRV_CTL_IOCTL_TLV_READ, &tlv_buf.hdr) < 0) return;
    (void)emit_tlv_item_json(fp, tlv_buf.data, sizeof(tlv_buf.data) / sizeof(tlv_buf.data[0]), info, 0);
}

void alsa_ctl_emit_controls_json(FILE *fp, int fd) {
    fputc('[', fp);
    if (fd < 0) {
        fputc(']', fp);
        return;
    }

    struct snd_ctl_elem_id *pids = NULL;
    unsigned int count = 0;
    if (read_elem_list(fd, &pids, &count) < 0 || !pids) {
        fputc(']', fp);
        return;
    }

    int first = 1;
    for (unsigned int i = 0; i < count; i++) {
        struct snd_ctl_elem_info info;
        memset(&info, 0, sizeof(info));
        info.id = pids[i];
        if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &info) < 0) continue;

        struct snd_ctl_elem_value val;
        memset(&val, 0, sizeof(val));
        val.id = info.id;
        int has_val = (info.access & SNDRV_CTL_ELEM_ACCESS_READ) &&
                      (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_READ, &val) == 0);

        unsigned int nvals = info.count;
        unsigned int max_vals = (info.type == SNDRV_CTL_ELEM_TYPE_BYTES)
                                    ? (unsigned int)sizeof(val.value.bytes.data)
                                    : (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER64 ? 64U : 128U);
        if (nvals > max_vals) nvals = max_vals;

        /* Collect enum item strings if enumerated */
        char enum_names[256][64];
        unsigned int nitems = 0;
        if (info.type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
            nitems = info.value.enumerated.items;
            if (nitems > 256) nitems = 256;
            for (unsigned int k = 0; k < nitems; k++) {
                struct snd_ctl_elem_info einfo = info;
                einfo.value.enumerated.item = k;
                if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &einfo) == 0) {
                    snprintf(enum_names[k], sizeof(enum_names[k]), "%s", einfo.value.enumerated.name);
                } else {
                    snprintf(enum_names[k], sizeof(enum_names[k]), "Item %u", k);
                }
            }
        }

        if (!first) fputc(',', fp);
        first = 0;

        char name_buf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN + 1];
        memcpy(name_buf, info.id.name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
        name_buf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN] = '\0';

        fprintf(fp, "{\"numid\":%u,\"index\":%u,\"count\":%u",
                info.id.numid, info.id.index, info.count);
        json_write_kv_str(fp, "iface", iface_to_str(info.id.iface), 1);
        json_write_kv_str(fp, "name", name_buf, 1);
        json_write_kv_str(fp, "type", type_to_str(info.type), 1);

        fputs(",\"access\":", fp);
        emit_access_json(fp, info.access);
        fprintf(fp, ",\"inactive\":%s,\"volatile\":%s",
                (info.access & SNDRV_CTL_ELEM_ACCESS_INACTIVE) ? "true" : "false",
                (info.access & SNDRV_CTL_ELEM_ACCESS_VOLATILE) ? "true" : "false");

        if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER) {
            fprintf(fp, ",\"min\":%ld,\"max\":%ld,\"step\":%ld",
                    info.value.integer.min, info.value.integer.max, info.value.integer.step);
            emit_tlv_db_json(fp, fd, info.id.numid, &info);
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER64) {
            fprintf(fp, ",\"min\":%lld,\"max\":%lld,\"step\":%lld",
                    info.value.integer64.min, info.value.integer64.max, info.value.integer64.step);
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
            fputs(",\"items\":[", fp);
            for (unsigned int k = 0; k < nitems; k++) {
                if (k > 0) fputc(',', fp);
                json_write_str(fp, enum_names[k]);
            }
            fputc(']', fp);
        }

        fputs(",\"values\":[", fp);
        if (has_val) {
            for (unsigned int v = 0; v < nvals; v++) {
                if (v > 0) fputc(',', fp);
                if (info.type == SNDRV_CTL_ELEM_TYPE_BOOLEAN) {
                    fputs(val.value.integer.value[v] ? "true" : "false", fp);
                } else if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER) {
                    fprintf(fp, "%ld", val.value.integer.value[v]);
                } else if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER64 && v < 64) {
                    fprintf(fp, "%lld", val.value.integer64.value[v]);
                } else if (info.type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
                    unsigned int idx = val.value.enumerated.item[v];
                    if (idx < nitems) json_write_str(fp, enum_names[idx]);
                    else fprintf(fp, "%u", idx);
                } else if (info.type == SNDRV_CTL_ELEM_TYPE_BYTES) {
                    fprintf(fp, "%u", (unsigned int)val.value.bytes.data[v]);
                } else {
                    fputs("null", fp);
                }
            }
        }
        fputs("]}", fp);
    }

    free(pids);
    fputc(']', fp);
}

int alsa_ctl_drain_events(FILE *fp, int fd, int card_index) {
    if (fd < 0) return 0;
    int got_any = 0;
    struct snd_ctl_event ev;
    while (read(fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
        if (ev.type != SNDRV_CTL_EVENT_ELEM) continue;
        got_any = 1;
        char name_buf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN + 1];
        memcpy(name_buf, ev.data.elem.id.name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
        name_buf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN] = '\0';

        fprintf(fp, "{\"type\":\"ctl_event\",\"card_index\":%d,\"numid\":%u,\"mask\":%u",
                card_index, ev.data.elem.id.numid, ev.data.elem.mask);
        json_write_kv_str(fp, "name", name_buf, 1);
        fputs("}\n", fp);
    }
    if (got_any) fflush(fp);
    return got_any;
}

int alsa_ctl_set_value(int fd, unsigned int numid, const char *name,
                       const char *const *vals, size_t nvals,
                       char *err_buf, size_t err_cap, unsigned int *out_numid) {
    if (fd < 0) {
        snprintf(err_buf, err_cap, "ALSA control device is not open");
        return -ENODEV;
    }
    if (nvals == 0) {
        snprintf(err_buf, err_cap, "No control values supplied");
        return -EINVAL;
    }

    struct snd_ctl_elem_info info;
    memset(&info, 0, sizeof(info));

    if (numid > 0) {
        info.id.numid = numid;
    } else if (name && name[0]) {
        struct snd_ctl_elem_id *pids = NULL;
        unsigned int count = 0;
        if (read_elem_list(fd, &pids, &count) < 0 || !pids) {
            snprintf(err_buf, err_cap, "Failed listing ALSA controls");
            return -EIO;
        }
        int found = 0;
        size_t name_len = strlen(name);
        for (unsigned int i = 0; i < count; i++) {
            char nbuf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN + 1];
            memcpy(nbuf, pids[i].name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
            nbuf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN] = '\0';
            if (strcmp(nbuf, name) == 0) {
                info.id = pids[i];
                found = 1;
                break;
            }
        }
        if (!found && name_len > (SNDRV_CTL_ELEM_ID_NAME_MAXLEN - 1)) {
            for (unsigned int i = 0; i < count; i++) {
                char nbuf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN + 1];
                memcpy(nbuf, pids[i].name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
                nbuf[SNDRV_CTL_ELEM_ID_NAME_MAXLEN] = '\0';
                if (strncmp(nbuf, name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN - 1) == 0) {
                    info.id = pids[i];
                    found = 1;
                    break;
                }
            }
        }
        free(pids);
        if (!found) {
            snprintf(err_buf, err_cap, "Control not found: %s", name);
            return -ENOENT;
        }
    } else {
        snprintf(err_buf, err_cap, "Either numid or name is required");
        return -EINVAL;
    }

    if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &info) < 0) {
        snprintf(err_buf, err_cap, "ELEM_INFO failed: %s", strerror(errno));
        return -errno;
    }
    if (!(info.access & SNDRV_CTL_ELEM_ACCESS_WRITE)) {
        snprintf(err_buf, err_cap, "Control is read-only");
        return -EACCES;
    }

    struct snd_ctl_elem_value val;
    memset(&val, 0, sizeof(val));
    val.id = info.id;
    if (info.access & SNDRV_CTL_ELEM_ACCESS_READ) {
        (void)ioctl(fd, SNDRV_CTL_IOCTL_ELEM_READ, &val);
    }

    unsigned int count = info.count;
    unsigned int max_vals = (info.type == SNDRV_CTL_ELEM_TYPE_BYTES)
                                ? (unsigned int)sizeof(val.value.bytes.data)
                                : (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER64 ? 64U : 128U);
    if (count > max_vals) count = max_vals;

    for (unsigned int i = 0; i < count; i++) {
        const char *vstr = (i < nvals) ? vals[i] : vals[0];
        if (info.type == SNDRV_CTL_ELEM_TYPE_BOOLEAN) {
            int b = (strcasecmp(vstr, "true") == 0 || strcasecmp(vstr, "on") == 0 || strcmp(vstr, "1") == 0);
            val.value.integer.value[i] = b ? 1 : 0;
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER) {
            char *endp = NULL;
            long iv = strtol(vstr, &endp, 0);
            if (endp == vstr || *endp != '\0') {
                snprintf(err_buf, err_cap, "Invalid integer value '%s'", vstr);
                return -EINVAL;
            }
            if (info.value.integer.max > info.value.integer.min) {
                if (iv < info.value.integer.min) iv = info.value.integer.min;
                if (iv > info.value.integer.max) iv = info.value.integer.max;
            }
            val.value.integer.value[i] = iv;
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_INTEGER64 && i < 64) {
            char *endp = NULL;
            long long iv64 = strtoll(vstr, &endp, 0);
            if (endp == vstr || *endp != '\0') {
                snprintf(err_buf, err_cap, "Invalid int64 value '%s'", vstr);
                return -EINVAL;
            }
            val.value.integer64.value[i] = iv64;
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_BYTES) {
            char *endp = NULL;
            long bv = strtol(vstr, &endp, 0);
            if (endp == vstr || *endp != '\0' || bv < 0 || bv > 255) {
                snprintf(err_buf, err_cap, "Invalid byte value '%s'", vstr);
                return -EINVAL;
            }
            val.value.bytes.data[i] = (unsigned char)bv;
        } else if (info.type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
            unsigned int nitems = info.value.enumerated.items;
            if (nitems > 256) nitems = 256;
            int matched_idx = -1;
            for (unsigned int k = 0; k < nitems; k++) {
                struct snd_ctl_elem_info einfo = info;
                einfo.value.enumerated.item = k;
                if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &einfo) == 0 &&
                    strcmp(einfo.value.enumerated.name, vstr) == 0) {
                    matched_idx = (int)k;
                    break;
                }
            }
            if (matched_idx < 0) {
                char *endp = NULL;
                long idx = strtol(vstr, &endp, 10);
                if (endp != vstr && *endp == '\0' && idx >= 0 && (unsigned long)idx < nitems) {
                    matched_idx = (int)idx;
                }
            }
            if (matched_idx < 0) {
                snprintf(err_buf, err_cap, "Invalid enum value '%s'", vstr);
                return -EINVAL;
            }
            val.value.enumerated.item[i] = (unsigned int)matched_idx;
        } else {
            snprintf(err_buf, err_cap, "Unsupported control type %d", (int)info.type);
            return -EINVAL;
        }
    }

    if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &val) < 0) {
        snprintf(err_buf, err_cap, "ELEM_WRITE failed: %s", strerror(errno));
        return -errno;
    }
    if (out_numid) *out_numid = info.id.numid;
    return 0;
}
