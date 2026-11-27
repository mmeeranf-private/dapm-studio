/* SPDX-License-Identifier: MIT */
#include "alsa_ctl.h"
#include "cmd_parse.h"

#include <assert.h>
#include <errno.h>
#include <linux/types.h>
#include <sound/asound.h>
#include <sound/tlv.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>

#define MOCK_CTL_FD 999

typedef struct {
    unsigned int numid;
    char name[SNDRV_CTL_ELEM_ID_NAME_MAXLEN];
    snd_ctl_elem_type_t type;
    unsigned int access;
    unsigned int count;
    long min_val;
    long max_val;
    long step;
    long int_vals[4];
    unsigned int enum_items;
    const char *enum_names[4];
    unsigned int enum_vals[4];
    unsigned int tlv[12];
    size_t tlv_bytes;
} mock_ctl;

static mock_ctl g_ctls[5];
static int g_event_pending = 1;

static void init_mock_card(void) {
    memset(g_ctls, 0, sizeof(g_ctls));

    /* 1: BOOL stereo switch */
    g_ctls[0].numid = 1;
    snprintf(g_ctls[0].name, sizeof(g_ctls[0].name), "Headphone Playback Switch");
    g_ctls[0].type = SNDRV_CTL_ELEM_TYPE_BOOLEAN;
    g_ctls[0].access = SNDRV_CTL_ELEM_ACCESS_READWRITE;
    g_ctls[0].count = 2;
    g_ctls[0].int_vals[0] = 1;
    g_ctls[0].int_vals[1] = 0;

    /* 2: Stereo INT volume with DB_SCALE TLV (-51.50dB, step 1.00dB, mute=1) */
    g_ctls[1].numid = 2;
    snprintf(g_ctls[1].name, sizeof(g_ctls[1].name), "Headphone Playback Volume");
    g_ctls[1].type = SNDRV_CTL_ELEM_TYPE_INTEGER;
    g_ctls[1].access = SNDRV_CTL_ELEM_ACCESS_READWRITE | SNDRV_CTL_ELEM_ACCESS_TLV_READ;
    g_ctls[1].count = 2;
    g_ctls[1].min_val = 0;
    g_ctls[1].max_val = 63;
    g_ctls[1].step = 1;
    g_ctls[1].int_vals[0] = 48;
    g_ctls[1].int_vals[1] = 48;
    g_ctls[1].tlv[0] = SNDRV_CTL_TLVT_DB_SCALE;
    g_ctls[1].tlv[1] = 8;
    g_ctls[1].tlv[2] = (unsigned int)(-5150);
    g_ctls[1].tlv[3] = 100 | SNDRV_CTL_TLVD_DB_SCALE_MUTE;
    g_ctls[1].tlv_bytes = 16;

    /* 3: ENUM mux */
    g_ctls[2].numid = 3;
    snprintf(g_ctls[2].name, sizeof(g_ctls[2].name), "HP Mux");
    g_ctls[2].type = SNDRV_CTL_ELEM_TYPE_ENUMERATED;
    g_ctls[2].access = SNDRV_CTL_ELEM_ACCESS_READWRITE;
    g_ctls[2].count = 1;
    g_ctls[2].enum_items = 3;
    g_ctls[2].enum_names[0] = "Output Mixer";
    g_ctls[2].enum_names[1] = "DAC Direct";
    g_ctls[2].enum_names[2] = "Mic Monitor";
    g_ctls[2].enum_vals[0] = 0;

    /* 4: Read-only & inactive control */
    g_ctls[3].numid = 4;
    snprintf(g_ctls[3].name, sizeof(g_ctls[3].name), "Status ReadOnly");
    g_ctls[3].type = SNDRV_CTL_ELEM_TYPE_BOOLEAN;
    g_ctls[3].access = SNDRV_CTL_ELEM_ACCESS_READ | SNDRV_CTL_ELEM_ACCESS_INACTIVE;
    g_ctls[3].count = 1;
    g_ctls[3].int_vals[0] = 0;

    /* 5: Kernel 43-char truncated control wrapped in DB_RANGE TLV */
    g_ctls[4].numid = 5;
    snprintf(g_ctls[4].name, sizeof(g_ctls[4].name), "Very Long Speaker Output Mixer Stage DAC Pl");
    g_ctls[4].type = SNDRV_CTL_ELEM_TYPE_INTEGER;
    g_ctls[4].access = SNDRV_CTL_ELEM_ACCESS_READWRITE | SNDRV_CTL_ELEM_ACCESS_TLV_READ;
    g_ctls[4].count = 1;
    g_ctls[4].min_val = 0;
    g_ctls[4].max_val = 31;
    g_ctls[4].step = 1;
    g_ctls[4].int_vals[0] = 15;
    g_ctls[4].tlv[0] = SNDRV_CTL_TLVT_DB_RANGE;
    g_ctls[4].tlv[1] = 24;
    g_ctls[4].tlv[2] = 0;
    g_ctls[4].tlv[3] = 31;
    g_ctls[4].tlv[4] = SNDRV_CTL_TLVT_DB_SCALE;
    g_ctls[4].tlv[5] = 8;
    g_ctls[4].tlv[6] = (unsigned int)(-3000);
    g_ctls[4].tlv[7] = 100;
    g_ctls[4].tlv_bytes = 32;
}

static mock_ctl *find_mock(const struct snd_ctl_elem_id *id) {
    for (size_t i = 0; i < 5; i++) {
        if (id->numid != 0 && g_ctls[i].numid == id->numid) return &g_ctls[i];
        if (id->numid == 0 && strcmp(g_ctls[i].name, (const char *)id->name) == 0) return &g_ctls[i];
    }
    return NULL;
}

int __real_ioctl(int fd, unsigned long req, ...);
ssize_t __real_read(int fd, void *buf, size_t count);

int __wrap_ioctl(int fd, unsigned long req, ...) {
    va_list ap;
    va_start(ap, req);
    void *arg = va_arg(ap, void *);
    va_end(ap);

    if (fd != MOCK_CTL_FD) {
        return __real_ioctl(fd, req, arg);
    }

    if (req == SNDRV_CTL_IOCTL_ELEM_LIST) {
        struct snd_ctl_elem_list *list = (struct snd_ctl_elem_list *)arg;
        list->count = 5;
        if (list->space > 0 && list->pids) {
            unsigned int n = list->space < 5 ? list->space : 5;
            for (unsigned int i = 0; i < n; i++) {
                memset(&list->pids[i], 0, sizeof(list->pids[i]));
                list->pids[i].numid = g_ctls[i].numid;
                list->pids[i].iface = SNDRV_CTL_ELEM_IFACE_MIXER;
                memcpy(list->pids[i].name, g_ctls[i].name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
            }
            list->used = n;
        }
        return 0;
    }

    if (req == SNDRV_CTL_IOCTL_ELEM_INFO) {
        struct snd_ctl_elem_info *info = (struct snd_ctl_elem_info *)arg;
        mock_ctl *c = find_mock(&info->id);
        if (!c) { errno = ENOENT; return -1; }
        unsigned int req_item = info->value.enumerated.item;
        memset(info, 0, sizeof(*info));
        info->id.numid = c->numid;
        info->id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
        memcpy(info->id.name, c->name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN);
        info->type = c->type;
        info->access = c->access;
        info->count = c->count;
        if (c->type == SNDRV_CTL_ELEM_TYPE_INTEGER) {
            info->value.integer.min = c->min_val;
            info->value.integer.max = c->max_val;
            info->value.integer.step = c->step;
        } else if (c->type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
            info->value.enumerated.items = c->enum_items;
            info->value.enumerated.item = req_item;
            if (req_item < c->enum_items) {
                snprintf(info->value.enumerated.name, sizeof(info->value.enumerated.name),
                         "%s", c->enum_names[req_item]);
            }
        }
        return 0;
    }

    if (req == SNDRV_CTL_IOCTL_ELEM_READ) {
        struct snd_ctl_elem_value *val = (struct snd_ctl_elem_value *)arg;
        mock_ctl *c = find_mock(&val->id);
        if (!c) { errno = ENOENT; return -1; }
        for (unsigned int i = 0; i < c->count; i++) {
            if (c->type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
                val->value.enumerated.item[i] = c->enum_vals[i];
            } else {
                val->value.integer.value[i] = c->int_vals[i];
            }
        }
        return 0;
    }

    if (req == SNDRV_CTL_IOCTL_ELEM_WRITE) {
        struct snd_ctl_elem_value *val = (struct snd_ctl_elem_value *)arg;
        mock_ctl *c = find_mock(&val->id);
        if (!c) { errno = ENOENT; return -1; }
        if (!(c->access & SNDRV_CTL_ELEM_ACCESS_WRITE)) { errno = EACCES; return -1; }
        for (unsigned int i = 0; i < c->count; i++) {
            if (c->type == SNDRV_CTL_ELEM_TYPE_ENUMERATED) {
                c->enum_vals[i] = val->value.enumerated.item[i];
            } else {
                c->int_vals[i] = val->value.integer.value[i];
            }
        }
        return 0;
    }

    if (req == SNDRV_CTL_IOCTL_TLV_READ) {
        struct snd_ctl_tlv *tlv = (struct snd_ctl_tlv *)arg;
        struct snd_ctl_elem_id id = {.numid = tlv->numid};
        mock_ctl *c = find_mock(&id);
        if (!c || c->tlv_bytes == 0) { errno = ENXIO; return -1; }
        memcpy(tlv->tlv, c->tlv, c->tlv_bytes);
        return 0;
    }

    errno = EINVAL;
    return -1;
}

ssize_t __wrap_read(int fd, void *buf, size_t count) {
    if (fd != MOCK_CTL_FD) {
        return __real_read(fd, buf, count);
    }
    if (!g_event_pending || count < sizeof(struct snd_ctl_event)) {
        errno = EAGAIN;
        return -1;
    }
    g_event_pending = 0;
    struct snd_ctl_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.type = SNDRV_CTL_EVENT_ELEM;
    ev.data.elem.mask = SNDRV_CTL_EVENT_MASK_VALUE;
    ev.data.elem.id.numid = 3;
    snprintf((char *)ev.data.elem.id.name, SNDRV_CTL_ELEM_ID_NAME_MAXLEN, "HP Mux");
    memcpy(buf, &ev, sizeof(ev));
    return (ssize_t)sizeof(ev);
}

static void test_cmd_parser(void) {
    dapmd_host_cmd cmd;
    /* Key-like words inside string values must NOT confuse top-level parsing */
    const char *raw =
        "{\"id\": 42, \"cmd\": \"set_ctl\", \"name\": \"HP \\\"Mux\\\"\", "
        "\"values\": [\"name:fake\", \"cmd:evil\", true, 48]}";
    assert(dapmd_parse_host_cmd(raw, &cmd) == 0);
    assert(cmd.has_id && cmd.id == 42);
    assert(strcmp(cmd.cmd, "set_ctl") == 0);
    assert(strcmp(cmd.name, "HP \"Mux\"") == 0);
    assert(cmd.nvalues == 4);
    assert(strcmp(cmd.values[0], "name:fake") == 0);
    assert(strcmp(cmd.values[1], "cmd:evil") == 0);
    assert(strcmp(cmd.values[2], "true") == 0);
    assert(strcmp(cmd.values[3], "48") == 0);

    assert(dapmd_parse_host_cmd("{bad json", &cmd) < 0);
    assert(dapmd_parse_host_cmd("{\"cmd\":\"ping\",\"name\":\"\\u00e9\\u2022\"}", &cmd) == 0);
    assert(strcmp(cmd.name, "\xc3\xa9\xe2\x80\xa2") == 0);
    assert(dapmd_parse_host_cmd("{\"cmd\":\"ping\",\"name\":\"\\uZZZZ\"}", &cmd) < 0);
}

static void test_alsa_ctl_ioctls(void) {
    init_mock_card();

    /* 1. Emit full JSON controls array to temporary memory stream / file */
    FILE *tmp = tmpfile();
    assert(tmp != NULL);
    alsa_ctl_emit_controls_json(tmp, MOCK_CTL_FD);
    rewind(tmp);
    char buf[8192];
    size_t n = fread(buf, 1, sizeof(buf) - 1, tmp);
    buf[n] = '\0';
    fclose(tmp);

    assert(strstr(buf, "\"name\":\"Headphone Playback Volume\"") != NULL);
    assert(strstr(buf, "\"min_db\":-51.50,\"step_db\":1.00,\"mute\":true") != NULL);
    assert(strstr(buf, "\"items\":[\"Output Mixer\",\"DAC Direct\",\"Mic Monitor\"]") != NULL);
    assert(strstr(buf, "\"inactive\":true") != NULL);
    assert(strstr(buf, "\"min_db\":-30.00,\"step_db\":1.00,\"mute\":false") != NULL);

    /* 2. Test writing ENUM by string label, BOOL stereo, clamped INT, 43-char name, and read-only rejection */
    char err[256] = "";
    unsigned int out_numid = 0;

    const char *mux_vals[] = {"DAC Direct"};
    assert(alsa_ctl_set_value(MOCK_CTL_FD, 0, "HP Mux", mux_vals, 1, err, sizeof(err), &out_numid) == 0);
    assert(out_numid == 3 && g_ctls[2].enum_vals[0] == 1);

    const char *bool_vals[] = {"false", "on"};
    assert(alsa_ctl_set_value(MOCK_CTL_FD, 1, NULL, bool_vals, 2, err, sizeof(err), &out_numid) == 0);
    assert(g_ctls[0].int_vals[0] == 0 && g_ctls[0].int_vals[1] == 1);

    const char *clamped_vals[] = {"999"};
    assert(alsa_ctl_set_value(MOCK_CTL_FD, 0, "Very Long Speaker Output Mixer Stage DAC Playback Switch",
                              clamped_vals, 1, err, sizeof(err), &out_numid) == 0);
    assert(out_numid == 5 && g_ctls[4].int_vals[0] == 31);

    const char *bad_int[] = {"not_a_number"};
    assert(alsa_ctl_set_value(MOCK_CTL_FD, 2, NULL, bad_int, 1, err, sizeof(err), &out_numid) == -EINVAL);

    const char *ro_vals[] = {"on"};
    assert(alsa_ctl_set_value(MOCK_CTL_FD, 4, NULL, ro_vals, 1, err, sizeof(err), &out_numid) == -EACCES);

    /* 3. Test draining ALSA control event */
    FILE *ev_fp = tmpfile();
    assert(ev_fp != NULL);
    assert(alsa_ctl_drain_events(ev_fp, MOCK_CTL_FD, 0) == 1);
    rewind(ev_fp);
    n = fread(buf, 1, sizeof(buf) - 1, ev_fp);
    buf[n] = '\0';
    fclose(ev_fp);
    assert(strstr(buf, "\"type\":\"ctl_event\"") != NULL);
    assert(strstr(buf, "\"name\":\"HP Mux\"") != NULL);
}

int main(void) {
    test_cmd_parser();
    test_alsa_ctl_ioctls();
    printf("alsa_ctl + cmd_parse mock-kernel tests ok\n");
    return 0;
}
