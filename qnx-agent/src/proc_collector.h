#ifndef QNX_PULSE_PROC_COLLECTOR_H
#define QNX_PULSE_PROC_COLLECTOR_H

#include <stdint.h>
#include <sys/types.h>

#define MAX_TOP_PROCS 8

typedef struct {
    uint32_t running;
    uint32_t ready;
    uint32_t send;
    uint32_t receive;
    uint32_t reply;
    uint32_t nanosleep;
    uint32_t mutex;
    uint32_t condvar;
    uint32_t sem;
    uint32_t sigwaitinfo;
    uint32_t intr;
    uint32_t other;
} thread_states_t;

typedef struct {
    pid_t pid;
    uint32_t threads;
    uint8_t prio;
    char policy[8];
    char name[32];
} proc_summary_t;

typedef struct {
    uint32_t process_count;
    uint32_t thread_count;
    uint32_t chancons;
    uint32_t fdcons;
    uint64_t free_mem_kb;
    thread_states_t states;
    proc_summary_t top_procs[MAX_TOP_PROCS];
    int top_proc_count;
} system_snapshot_t;

void proc_collector_snapshot(system_snapshot_t *snap);

#endif /* QNX_PULSE_PROC_COLLECTOR_H */
