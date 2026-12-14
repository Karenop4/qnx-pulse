#ifndef QNX_PULSE_IPC_PROBE_H
#define QNX_PULSE_IPC_PROBE_H

#include <pthread.h>
#include <stdint.h>

#define MAX_STRESS_THREADS 16

typedef struct {
    int chid;
    int coid;
    volatile int running;
    pthread_t server_tid;
    uint64_t cycles_per_sec;
} ipc_probe_t;

typedef struct {
    int chid;
    int coid;
    int num_workers;
    volatile int running;
    pthread_t server_tid;
    pthread_t worker_tids[MAX_STRESS_THREADS];
} stress_workload_t;

int ipc_probe_init(ipc_probe_t *probe);
double ipc_probe_measure_us(const ipc_probe_t *probe, uint64_t seq);
void ipc_probe_destroy(ipc_probe_t *probe);

int stress_workload_start(stress_workload_t *stress, int num_threads);
void stress_workload_stop(stress_workload_t *stress);

uint64_t time_now_us_realtime(void);
uint64_t time_now_us_monotonic(void);

#endif /* QNX_PULSE_IPC_PROBE_H */
