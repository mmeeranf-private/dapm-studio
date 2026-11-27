/* SPDX-License-Identifier: MIT */
#include "alsa_ctl.h"
#include "cmd_parse.h"
#include "debugfs.h"
#include "json_out.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

#ifndef DAPMD_VERSION
#define DAPMD_VERSION "0.1.0"
#endif

#define DAPMD_MAX_CMD_LINE (1024U * 1024U)

static uint64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
}

static int drain_tracefs_events(int *trace_fd) {
    if (!trace_fd || *trace_fd < 0) return 0;
    char buf[4096];
    int got_dapm = 0;
    for (;;) {
        ssize_t n = read(*trace_fd, buf, sizeof(buf) - 1);
        if (n > 0) {
            buf[n] = '\0';
            if (strstr(buf, "snd_soc_dapm") != NULL) {
                got_dapm = 1;
            }
            continue;
        }
        if (n == 0) {
            /* Writer closed FIFO/pipe; close fd so poll() does not spin on POLLHUP. */
            close(*trace_fd);
            *trace_fd = -1;
            break;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) break;
        if (errno == EINTR) continue;
        close(*trace_fd);
        *trace_fd = -1;
        break;
    }
    return got_dapm;
}

static void emit_hello(FILE *fp, const char *debugfs_root, int has_tracefs) {
    struct utsname uts;
    const char *arch = (uname(&uts) == 0) ? uts.machine : "unknown";
    int has_debugfs = (access(debugfs_root, R_OK) == 0);

    fputs("{\"type\":\"hello\",\"protocol_version\":1,\"collector\":\"dapmd\"", fp);
    json_write_kv_str(fp, "arch", arch, 1);
    fprintf(fp,
            ",\"capabilities\":{\"debugfs\":%s,\"raw_ctl_ioctl\":true,"
            "\"alsactl_monitor\":false,\"amixer\":false,\"tinymix\":false,\"tracefs\":%s}}\n",
            has_debugfs ? "true" : "false",
            has_tracefs ? "true" : "false");
    fflush(fp);
}

static void emit_cards(FILE *fp, long req_id, const char *debugfs_root, const char *proc_asound_root) {
    dapm_card_entry *cards = NULL;
    size_t count = 0;
    int rc = dapm_list_cards(debugfs_root, proc_asound_root, &cards, &count);
    if (rc < 0) {
        fprintf(fp, "{\"type\":\"error\",\"id\":%ld,\"code\":\"ENOENT\"", req_id);
        json_write_kv_str(fp, "message", strerror(-rc), 1);
        fputs("}\n", fp);
        fflush(fp);
        return;
    }

    fprintf(fp, "{\"type\":\"cards\",\"id\":%ld,\"cards\":[", req_id);
    for (size_t i = 0; i < count; i++) {
        if (i > 0) fputc(',', fp);
        fputc('{', fp);
        json_write_kv_str(fp, "debugfs_name", cards[i].debugfs_name, 0);
        fprintf(fp, ",\"alsa_index\":%d", cards[i].alsa_index);
        json_write_kv_str(fp, "alsa_id", cards[i].alsa_id, 1);
        json_write_kv_str(fp, "longname", cards[i].longname, 1);
        fputc('}', fp);
    }
    fputs("]}\n", fp);
    fflush(fp);
    dapm_free_cards(cards, count);
}

static void emit_snapshot(FILE *fp, long req_id, const char *debugfs_root, const char *proc_asound_root,
                          const char *card_name, int alsa_index, int ctl_fd, dapm_tree_state *curr_state) {
    dapm_tree_state fresh;
    int rc = dapm_read_card_tree(debugfs_root, card_name, &fresh);
    if (rc < 0) {
        fprintf(fp, "{\"type\":\"error\",\"id\":%ld,\"code\":\"ENOENT\"", req_id);
        json_write_kv_str(fp, "message", strerror(-rc), 1);
        fputs("}\n", fp);
        fflush(fp);
        return;
    }

    fprintf(fp, "{\"type\":\"snapshot\",\"id\":%ld,\"collector\":\"dapmd\"", req_id);
    json_write_kv_str(fp, "card", card_name, 1);
    fprintf(fp, ",\"alsa_index\":%d,\"timestamp_ms\":%llu,\"bias_levels\":",
            alsa_index, (unsigned long long)now_ms());
    dapm_emit_bias_json(fp, &fresh);
    fputs(",\"widgets\":", fp);
    dapm_emit_widgets_json(fp, &fresh);
    fputs(",\"controls_format\":\"dapmd_json\",\"controls\":", fp);
    alsa_ctl_emit_controls_json(fp, ctl_fd);
    fputs(",\"streams\":", fp);
    dapm_emit_streams_json(fp, proc_asound_root, alsa_index);
    fputs("}\n", fp);
    fflush(fp);

    dapm_tree_free(curr_state);
    *curr_state = fresh;
}

/* JSON command parsing handled by cmd_parse.h */

static int resolve_alsa_index(const char *debugfs_root, const char *proc_asound_root, const char *card_name) {
    dapm_card_entry *cards = NULL;
    size_t count = 0;
    int idx = -1;
    if (dapm_list_cards(debugfs_root, proc_asound_root, &cards, &count) == 0) {
        for (size_t i = 0; i < count; i++) {
            if (strcmp(cards[i].debugfs_name, card_name) == 0) {
                idx = cards[i].alsa_index;
                break;
            }
        }
        dapm_free_cards(cards, count);
    }
    return idx;
}

static char *read_stdin_line(FILE *fp, int *out_eof, int *out_too_long) {
    *out_eof = 0;
    *out_too_long = 0;
    size_t cap = 4096;
    size_t len = 0;
    char *buf = malloc(cap);
    if (!buf) return NULL;

    for (;;) {
        if (!fgets(buf + len, (int)(cap - len), fp)) {
            if (len == 0) {
                free(buf);
                *out_eof = 1;
                return NULL;
            }
            break;
        }
        len += strlen(buf + len);
        if (len > 0 && buf[len - 1] == '\n') {
            break;
        }
        if (cap >= DAPMD_MAX_CMD_LINE) {
            int ch;
            while ((ch = fgetc(fp)) != EOF && ch != '\n') {}
            free(buf);
            *out_too_long = 1;
            return NULL;
        }
        size_t ncap = cap * 2;
        if (ncap > DAPMD_MAX_CMD_LINE) ncap = DAPMD_MAX_CMD_LINE;
        char *nb = realloc(buf, ncap);
        if (!nb) {
            free(buf);
            return NULL;
        }
        buf = nb;
        cap = ncap;
    }
    return buf;
}

static void usage(const char *prog) {
    fprintf(stderr,
            "Usage: %s [--stdio] [--card NAME] [--debugfs-root PATH] [--proc-asound PATH]\n"
            "          [--tracefs-pipe PATH] [--interval-ms MS] [--list-cards] [--oneshot] [--version]\n",
            prog);
}

int main(int argc, char **argv) {
    const char *debugfs_root = "/sys/kernel/debug/asoc";
    const char *proc_asound_root = "/proc/asound";
    const char *tracefs_pipe = "/sys/kernel/tracing/trace_pipe";
    char active_card[256] = "";
    int interval_ms = 500;
    int oneshot = 0;
    int list_only = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--stdio") == 0) {
            continue;
        } else if (strcmp(argv[i], "--oneshot") == 0) {
            oneshot = 1;
        } else if (strcmp(argv[i], "--list-cards") == 0) {
            list_only = 1;
        } else if (strcmp(argv[i], "--version") == 0 || strcmp(argv[i], "-V") == 0) {
            printf("dapmd %s\n", DAPMD_VERSION);
            return 0;
        } else if (strcmp(argv[i], "--card") == 0 && i + 1 < argc) {
            const char *carg = argv[++i];
            if (!dapm_is_safe_name(carg)) {
                fprintf(stderr, "Invalid card name: %s\n", carg);
                return 2;
            }
            snprintf(active_card, sizeof(active_card), "%s", carg);
        } else if (strcmp(argv[i], "--debugfs-root") == 0 && i + 1 < argc) {
            debugfs_root = argv[++i];
        } else if (strcmp(argv[i], "--proc-asound") == 0 && i + 1 < argc) {
            proc_asound_root = argv[++i];
        } else if (strcmp(argv[i], "--tracefs-pipe") == 0 && i + 1 < argc) {
            tracefs_pipe = argv[++i];
        } else if (strcmp(argv[i], "--interval-ms") == 0 && i + 1 < argc) {
            char *endp = NULL;
            long val = strtol(argv[++i], &endp, 10);
            if (!endp || *endp != '\0' || val < 1 || val > 60000) {
                fprintf(stderr, "Invalid interval-ms\n");
                return 2;
            }
            interval_ms = (val < 50) ? 50 : (int)val;
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            usage(argv[0]);
            return 0;
        } else {
            usage(argv[0]);
            return 2;
        }
    }

    int trace_fd = (tracefs_pipe && tracefs_pipe[0]) ? open(tracefs_pipe, O_RDONLY | O_NONBLOCK) : -1;
    emit_hello(stdout, debugfs_root, trace_fd >= 0);
    if (list_only) {
        if (trace_fd >= 0) close(trace_fd);
        emit_cards(stdout, 0, debugfs_root, proc_asound_root);
        return 0;
    }

    if (!active_card[0]) {
        dapm_card_entry *cards = NULL;
        size_t count = 0;
        if (dapm_list_cards(debugfs_root, proc_asound_root, &cards, &count) == 0 && count > 0) {
            snprintf(active_card, sizeof(active_card), "%s", cards[0].debugfs_name);
            dapm_free_cards(cards, count);
        }
    }

    int alsa_index = active_card[0] ? resolve_alsa_index(debugfs_root, proc_asound_root, active_card) : -1;
    int ctl_fd = alsa_ctl_open(alsa_index, 1);

    dapm_tree_state curr_state;
    dapm_tree_init(&curr_state);

    if (active_card[0]) {
        emit_snapshot(stdout, 0, debugfs_root, proc_asound_root, active_card, alsa_index, ctl_fd, &curr_state);
    }
    if (oneshot) {
        dapm_tree_free(&curr_state);
        alsa_ctl_close(ctl_fd);
        if (trace_fd >= 0) close(trace_fd);
        return 0;
    }

    for (;;) {
        struct pollfd fds[3];
        nfds_t nfds = 1;
        int ctl_slot = -1;
        int trace_slot = -1;
        fds[0].fd = STDIN_FILENO;
        fds[0].events = POLLIN;
        fds[0].revents = 0;
        if (ctl_fd >= 0) {
            ctl_slot = (int)nfds;
            fds[nfds].fd = ctl_fd;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }
        if (trace_fd >= 0) {
            trace_slot = (int)nfds;
            fds[nfds].fd = trace_fd;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }

        int prc = poll(fds, nfds, interval_ms);
        if (prc < 0 && errno == EINTR) continue;

        int force_diff = 0;
        if (ctl_slot >= 0 && (fds[ctl_slot].revents & POLLIN)) {
            if (alsa_ctl_drain_events(stdout, ctl_fd, alsa_index)) {
                force_diff = 1;
            }
        }
        if (trace_slot >= 0 && (fds[trace_slot].revents & (POLLIN | POLLHUP | POLLERR))) {
            if (drain_tracefs_events(&trace_fd)) {
                force_diff = 1;
            }
        }

        if (fds[0].revents & (POLLIN | POLLHUP | POLLERR)) {
            int is_eof = 0, too_long = 0;
            char *line = read_stdin_line(stdin, &is_eof, &too_long);
            if (!line) {
                if (too_long) {
                    fputs("{\"type\":\"error\",\"id\":0,\"code\":\"LINE_TOO_LONG\",\"message\":\"Command exceeds max length\"}\n", stdout);
                    fflush(stdout);
                    continue;
                }
                if (is_eof) break;
                break;
            }
            dapmd_host_cmd parsed;
            int parse_rc = dapmd_parse_host_cmd(line, &parsed);
            free(line);
            if (parse_rc < 0) {
                fputs("{\"type\":\"error\",\"id\":0,\"code\":\"BAD_JSON\",\"message\":\"Malformed command\"}\n", stdout);
                fflush(stdout);
                continue;
            }
            long req_id = parsed.has_id ? parsed.id : 0;

            if (strcmp(parsed.cmd, "quit") == 0) {
                break;
            } else if (strcmp(parsed.cmd, "ping") == 0) {
                fprintf(stdout, "{\"type\":\"pong\",\"id\":%ld,\"timestamp_ms\":%llu}\n",
                        req_id, (unsigned long long)now_ms());
                fflush(stdout);
            } else if (strcmp(parsed.cmd, "select_card") == 0) {
                if (!dapm_is_safe_name(parsed.card)) {
                    fprintf(stdout, "{\"type\":\"error\",\"id\":%ld,\"code\":\"EINVAL\",\"message\":\"Invalid card name\"}\n", req_id);
                    fflush(stdout);
                } else {
                    snprintf(active_card, sizeof(active_card), "%s", parsed.card);
                    alsa_ctl_close(ctl_fd);
                    alsa_index = resolve_alsa_index(debugfs_root, proc_asound_root, active_card);
                    ctl_fd = alsa_ctl_open(alsa_index, 1);
                    emit_snapshot(stdout, req_id, debugfs_root, proc_asound_root,
                                  active_card, alsa_index, ctl_fd, &curr_state);
                }
            } else if (strcmp(parsed.cmd, "list_cards") == 0) {
                emit_cards(stdout, req_id, debugfs_root, proc_asound_root);
            } else if (strcmp(parsed.cmd, "snapshot") == 0) {
                if (parsed.card[0]) {
                    if (!dapm_is_safe_name(parsed.card)) {
                        fprintf(stdout, "{\"type\":\"error\",\"id\":%ld,\"code\":\"EINVAL\",\"message\":\"Invalid card name\"}\n", req_id);
                        fflush(stdout);
                        continue;
                    }
                    if (strcmp(parsed.card, active_card) != 0) {
                        snprintf(active_card, sizeof(active_card), "%s", parsed.card);
                        alsa_ctl_close(ctl_fd);
                        alsa_index = resolve_alsa_index(debugfs_root, proc_asound_root, active_card);
                        ctl_fd = alsa_ctl_open(alsa_index, 1);
                    }
                }
                if (active_card[0]) {
                    emit_snapshot(stdout, req_id, debugfs_root, proc_asound_root,
                                  active_card, alsa_index, ctl_fd, &curr_state);
                }
            } else if (strcmp(parsed.cmd, "set_ctl") == 0) {
                const char *val_ptrs[DAPMD_MAX_VALS];
                for (size_t k = 0; k < parsed.nvalues; k++) val_ptrs[k] = parsed.values[k];

                char err_buf[256] = "";
                unsigned int out_numid = 0;
                int s_rc = alsa_ctl_set_value(ctl_fd,
                                              (unsigned int)(parsed.has_numid && parsed.numid > 0 ? parsed.numid : 0),
                                              parsed.name, val_ptrs, parsed.nvalues,
                                              err_buf, sizeof(err_buf), &out_numid);
                if (s_rc < 0) {
                    fprintf(stdout, "{\"type\":\"error\",\"id\":%ld,\"code\":\"CTL_ERR\"", req_id);
                    json_write_kv_str(stdout, "message", err_buf, 1);
                    fputs("}\n", stdout);
                } else {
                    fprintf(stdout, "{\"type\":\"ctl_ack\",\"id\":%ld,\"ok\":true,\"numid\":%u}\n",
                            req_id, out_numid);
                    force_diff = 1;
                }
                fflush(stdout);
            }
        }

        if (active_card[0] && (prc == 0 || force_diff)) {
            dapm_tree_state fresh;
            if (dapm_read_card_tree(debugfs_root, active_card, &fresh) == 0) {
                dapm_emit_diff_json(stdout, active_card, now_ms(), &curr_state, &fresh);
                dapm_tree_free(&curr_state);
                curr_state = fresh;
            }
        }
    }

    dapm_tree_free(&curr_state);
    alsa_ctl_close(ctl_fd);
    if (trace_fd >= 0) close(trace_fd);
    return 0;
}
