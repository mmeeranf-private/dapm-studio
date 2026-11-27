/* SPDX-License-Identifier: MIT */
#ifndef DAPMD_DEBUGFS_H
#define DAPMD_DEBUGFS_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
    char *component;
    char *name;
    char *raw;
    uint64_t hash;
} dapm_widget_entry;

typedef struct {
    char *component;
    char *level;
} dapm_bias_entry;

typedef struct {
    dapm_widget_entry *widgets;
    size_t widget_count;
    size_t widget_cap;
    dapm_bias_entry *biases;
    size_t bias_count;
    size_t bias_cap;
} dapm_tree_state;

typedef struct {
    char *debugfs_name;
    int alsa_index;
    char *alsa_id;
    char *longname;
} dapm_card_entry;

int dapm_is_safe_name(const char *name);

void dapm_tree_init(dapm_tree_state *st);
void dapm_tree_free(dapm_tree_state *st);

int dapm_list_cards(const char *debugfs_root, const char *proc_asound_root,
                    dapm_card_entry **out_cards, size_t *out_count);
void dapm_free_cards(dapm_card_entry *cards, size_t count);

int dapm_read_card_tree(const char *debugfs_root, const char *card_name,
                        dapm_tree_state *out);

void dapm_emit_widgets_json(FILE *fp, const dapm_tree_state *st);
void dapm_emit_bias_json(FILE *fp, const dapm_tree_state *st);
int dapm_emit_diff_json(FILE *fp, const char *card_name, uint64_t timestamp_ms,
                        const dapm_tree_state *prev, const dapm_tree_state *curr);
void dapm_emit_streams_json(FILE *fp, const char *proc_asound_root, int alsa_index);

#endif
