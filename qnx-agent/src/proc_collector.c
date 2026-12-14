#include "proc_collector.h"

#include <ctype.h>
#include <devctl.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <stdio.h>
#include <string.h>
#include <sys/procfs.h>
#include <sys/stat.h>
#include <sys/states.h>
#include <unistd.h>

static int is_numeric_name(const char *s) {
    if (!s || *s == '\0') {
        return 0;
    }
    for (; *s != '\0'; ++s) {
        if (!isdigit((unsigned char)*s)) {
            return 0;
        }
    }
    return 1;
}

static void sanitize_proc_name(const char *src, char *dst, size_t dst_size) {
    size_t j = 0;
    const char *base = strrchr(src, '/');
    const char *p = (base != NULL && base[1] != '\0') ? (base + 1) : src;
    for (; *p != '\0' && j + 1 < dst_size; ++p) {
        unsigned char c = (unsigned char)*p;
        if (c == '"' || c == '\\' || c < 0x20 || c > 0x7e) {
            continue;
        }
        dst[j++] = (char)c;
    }
    if (j == 0 && dst_size > 1) {
        strncpy(dst, "unknown", dst_size - 1);
        dst[dst_size - 1] = '\0';
    } else {
        dst[j] = '\0';
    }
}

static void record_thread_state(thread_states_t *st, uint8_t state) {
    switch (state) {
        case STATE_RUNNING:     st->running++; break;
        case STATE_READY:       st->ready++; break;
        case STATE_SEND:        st->send++; break;
        case STATE_RECEIVE:     st->receive++; break;
        case STATE_REPLY:       st->reply++; break;
        case STATE_NANOSLEEP:   st->nanosleep++; break;
        case STATE_MUTEX:       st->mutex++; break;
        case STATE_CONDVAR:     st->condvar++; break;
        case STATE_SEM:         st->sem++; break;
        case STATE_SIGWAITINFO: st->sigwaitinfo++; break;
        case STATE_INTR:        st->intr++; break;
        default:                st->other++; break;
    }
}

static const char *policy_to_str(uint8_t policy) {
    switch (policy) {
        case SCHED_FIFO:     return "FIFO";
        case SCHED_RR:       return "RR";
        case SCHED_SPORADIC: return "SPOR";
        default:             return "OTHER";
    }
}

static void insert_top_proc(system_snapshot_t *snap, pid_t pid, uint32_t threads,
                            uint8_t prio, uint8_t policy, const char *name) {
    int idx = -1;
    if (snap->top_proc_count < MAX_TOP_PROCS) {
        idx = snap->top_proc_count++;
    } else {
        int min_idx = 0;
        for (int i = 1; i < MAX_TOP_PROCS; ++i) {
            if (snap->top_procs[i].threads < snap->top_procs[min_idx].threads) {
                min_idx = i;
            }
        }
        if (threads > snap->top_procs[min_idx].threads) {
            idx = min_idx;
        }
    }
    if (idx >= 0) {
        snap->top_procs[idx].pid = pid;
        snap->top_procs[idx].threads = threads;
        snap->top_procs[idx].prio = prio;
        snprintf(snap->top_procs[idx].policy, sizeof(snap->top_procs[idx].policy),
                 "%s", policy_to_str(policy));
        sanitize_proc_name(name, snap->top_procs[idx].name, sizeof(snap->top_procs[idx].name));
    }
}

void proc_collector_snapshot(system_snapshot_t *snap) {
    if (!snap) {
        return;
    }
    memset(snap, 0, sizeof(*snap));

    struct stat proc_st;
    if (stat("/proc", &proc_st) == 0 && proc_st.st_size > 0) {
        snap->free_mem_kb = (uint64_t)proc_st.st_size / 1024ULL;
    }

    DIR *dir = opendir("/proc");
    if (!dir) {
        return;
    }

    struct dirent *ent;
    while ((ent = readdir(dir)) != NULL) {
        if (!is_numeric_name(ent->d_name)) {
            continue;
        }

        char as_path[64];
        int n = snprintf(as_path, sizeof(as_path), "/proc/%.20s/as", ent->d_name);
        if (n <= 0 || (size_t)n >= sizeof(as_path)) {
            continue;
        }

        int fd = open(as_path, O_RDONLY);
        if (fd < 0) {
            continue;
        }

        procfs_info pinfo;
        memset(&pinfo, 0, sizeof(pinfo));
        if (devctl(fd, DCMD_PROC_INFO, &pinfo, sizeof(pinfo), NULL) == EOK) {
            snap->process_count++;
            snap->chancons += pinfo.num_chancons;
            snap->fdcons += pinfo.num_fdcons;

            struct {
                procfs_debuginfo info;
                char path[256];
            } dinfo;
            memset(&dinfo, 0, sizeof(dinfo));
            const char *pname = "proc";
            if (devctl(fd, DCMD_PROC_MAPDEBUG_BASE, &dinfo, sizeof(dinfo), NULL) == EOK &&
                dinfo.info.path[0] != '\0') {
                pname = dinfo.info.path;
            } else if (pinfo.pid == 1) {
                pname = "procnto-smp-instr";
            }

            uint32_t counted_threads = 0;
            uint8_t max_prio = pinfo.priority;
            uint8_t top_policy = SCHED_OTHER;
            int has_policy = 0;
            procfs_status tstatus;
            memset(&tstatus, 0, sizeof(tstatus));
            tstatus.tid = 1;
            while (devctl(fd, DCMD_PROC_TIDSTATUS, &tstatus, sizeof(tstatus), NULL) == EOK) {
                if (tstatus.tid == 0) {
                    break;
                }
                record_thread_state(&snap->states, tstatus.state);
                if (!has_policy || tstatus.priority > max_prio) {
                    max_prio = tstatus.priority;
                    top_policy = tstatus.policy;
                    has_policy = 1;
                } else if (tstatus.priority == max_prio && tstatus.policy == SCHED_FIFO) {
                    top_policy = SCHED_FIFO;
                }
                counted_threads++;
                snap->thread_count++;
                tstatus.tid++;
            }

            uint32_t proc_threads = counted_threads > 0 ? counted_threads : pinfo.num_threads;
            insert_top_proc(snap, pinfo.pid, proc_threads, max_prio, top_policy, pname);
        }

        /* Guaranteed close on all paths to prevent FD leaks */
        close(fd);
    }

    closedir(dir);
}
