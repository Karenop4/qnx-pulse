#include "ipc_probe.h"

#include <errno.h>
#include <sched.h>
#include <stdio.h>
#include <string.h>
#include <sys/netmgr.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>
#include <time.h>

typedef struct {
    uint64_t seq;
    uint64_t t_send_cycles;
} ipc_ping_msg_t;

typedef struct {
    uint64_t seq;
    uint64_t t_reply_cycles;
} ipc_pong_msg_t;

uint64_t time_now_us_realtime(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_REALTIME, &ts) == 0) {
        return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000L);
    }
    return 0;
}

uint64_t time_now_us_monotonic(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0) {
        return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000L);
    }
    return 0;
}

static void *ipc_echo_server(void *arg) {
    ipc_probe_t *probe = (ipc_probe_t *)arg;
    ipc_ping_msg_t req;
    ipc_pong_msg_t rep;

    while (probe->running) {
        int rcvid = MsgReceive(probe->chid, &req, sizeof(req), NULL);
        if (rcvid == -1) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }
        if (rcvid == 0) {
            break;
        }
        rep.seq = req.seq;
        rep.t_reply_cycles = ClockCycles();
        MsgReply(rcvid, EOK, &rep, sizeof(rep));
    }
    return NULL;
}

int ipc_probe_init(ipc_probe_t *probe) {
    if (!probe) {
        return -1;
    }
    memset(probe, 0, sizeof(*probe));
    probe->chid = -1;
    probe->coid = -1;
    probe->cycles_per_sec = SYSPAGE_ENTRY(qtime)->cycles_per_sec;

    probe->chid = ChannelCreate(0);
    if (probe->chid == -1) {
        perror("ChannelCreate");
        return -1;
    }
    probe->running = 1;

    if (pthread_create(&probe->server_tid, NULL, ipc_echo_server, probe) != 0) {
        perror("pthread_create(ipc_echo_server)");
        probe->running = 0;
        ChannelDestroy(probe->chid);
        probe->chid = -1;
        return -1;
    }

    probe->coid = ConnectAttach(ND_LOCAL_NODE, 0, probe->chid, _NTO_SIDE_CHANNEL, 0);
    if (probe->coid == -1) {
        perror("ConnectAttach");
        probe->running = 0;
        ChannelDestroy(probe->chid);
        pthread_join(probe->server_tid, NULL);
        probe->chid = -1;
        return -1;
    }
    return 0;
}

double ipc_probe_measure_us(const ipc_probe_t *probe, uint64_t seq) {
    if (!probe || probe->coid < 0) {
        return 0.0;
    }

    ipc_ping_msg_t req;
    ipc_pong_msg_t rep;
    req.seq = seq;

    if (probe->cycles_per_sec > 0) {
        uint64_t t0 = ClockCycles();
        req.t_send_cycles = t0;
        if (MsgSend(probe->coid, &req, sizeof(req), &rep, sizeof(rep)) == -1) {
            return -1.0;
        }
        uint64_t t1 = ClockCycles();
        uint64_t delta = (t1 >= t0) ? (t1 - t0) : 0;
        return ((double)delta * 1000000.0) / (double)probe->cycles_per_sec;
    }

    uint64_t t0 = time_now_us_monotonic();
    req.t_send_cycles = t0;
    if (MsgSend(probe->coid, &req, sizeof(req), &rep, sizeof(rep)) == -1) {
        return -1.0;
    }
    uint64_t t1 = time_now_us_monotonic();
    return (t1 >= t0) ? (double)(t1 - t0) : 0.0;
}

void ipc_probe_destroy(ipc_probe_t *probe) {
    if (!probe) {
        return;
    }
    probe->running = 0;
    if (probe->coid >= 0) {
        MsgSendPulse(probe->coid, -1, _PULSE_CODE_MINAVAIL, 0);
        ConnectDetach(probe->coid);
        probe->coid = -1;
    }
    if (probe->chid >= 0) {
        pthread_join(probe->server_tid, NULL);
        ChannelDestroy(probe->chid);
        probe->chid = -1;
    }
}

/* Integrated QNX RTOS Stress Workload (--stress <threads>) */

static void *stress_ipc_server(void *arg) {
    stress_workload_t *stress = (stress_workload_t *)arg;
    uint64_t payload = 0;

    while (stress->running) {
        int rcvid = MsgReceive(stress->chid, &payload, sizeof(payload), NULL);
        if (rcvid == -1) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }
        if (rcvid == 0) {
            break;
        }
        /* Brief deterministic busy loop to create realistic IPC reply contention */
        volatile uint32_t spin = 0;
        for (uint32_t i = 0; i < 4000; ++i) {
            spin += i;
        }
        payload += spin;
        MsgReply(rcvid, EOK, &payload, sizeof(payload));
    }
    return NULL;
}

static void *stress_worker_thread(void *arg) {
    stress_workload_t *stress = (stress_workload_t *)arg;
    uint64_t req = 1;
    uint64_t rep = 0;
    struct timespec pause_ts = {0, 2000000L}; /* 2 ms yield */

    while (stress->running) {
        /* CPU contention burst */
        volatile uint64_t acc = req;
        for (uint32_t i = 0; i < 35000; ++i) {
            acc = (acc * 1103515245ULL + 12345ULL) ^ i;
        }
        req = acc;

        /* Contended synchronous QNX IPC message */
        if (MsgSend(stress->coid, &req, sizeof(req), &rep, sizeof(rep)) == -1) {
            if (!stress->running) {
                break;
            }
        }
        nanosleep(&pause_ts, NULL);
    }
    return NULL;
}

int stress_workload_start(stress_workload_t *stress, int num_threads) {
    if (!stress || num_threads <= 0) {
        return 0;
    }
    memset(stress, 0, sizeof(*stress));
    stress->chid = -1;
    stress->coid = -1;
    if (num_threads > MAX_STRESS_THREADS) {
        num_threads = MAX_STRESS_THREADS;
    }

    stress->chid = ChannelCreate(0);
    if (stress->chid == -1) {
        perror("ChannelCreate(stress)");
        return -1;
    }
    stress->running = 1;

    pthread_attr_t srv_attr;
    pthread_attr_init(&srv_attr);
    struct sched_param srv_param;
    memset(&srv_param, 0, sizeof(srv_param));
    srv_param.sched_priority = 13;
    pthread_attr_setinheritsched(&srv_attr, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&srv_attr, SCHED_FIFO);
    pthread_attr_setschedparam(&srv_attr, &srv_param);

    if (pthread_create(&stress->server_tid, &srv_attr, stress_ipc_server, stress) != 0) {
        /* Fallback to default attributes if priority is restricted */
        if (pthread_create(&stress->server_tid, NULL, stress_ipc_server, stress) != 0) {
            pthread_attr_destroy(&srv_attr);
            stress->running = 0;
            ChannelDestroy(stress->chid);
            stress->chid = -1;
            return -1;
        }
    }
    pthread_attr_destroy(&srv_attr);

    stress->coid = ConnectAttach(ND_LOCAL_NODE, 0, stress->chid, _NTO_SIDE_CHANNEL, 0);
    if (stress->coid == -1) {
        stress->running = 0;
        ChannelDestroy(stress->chid);
        pthread_join(stress->server_tid, NULL);
        stress->chid = -1;
        return -1;
    }

    for (int i = 0; i < num_threads; ++i) {
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        struct sched_param param;
        memset(&param, 0, sizeof(param));
        int policy = (i % 2 == 0) ? SCHED_FIFO : SCHED_RR;
        param.sched_priority = (i % 2 == 0) ? 12 : 11;
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, policy);
        pthread_attr_setschedparam(&attr, &param);

        int rc = pthread_create(&stress->worker_tids[i], &attr, stress_worker_thread, stress);
        if (rc != 0) {
            rc = pthread_create(&stress->worker_tids[i], NULL, stress_worker_thread, stress);
        }
        pthread_attr_destroy(&attr);
        if (rc == 0) {
            stress->num_workers++;
        }
    }

    printf("qnx-pulse-agent stress mode enabled: %d worker threads (SCHED_FIFO/SCHED_RR + IPC)\n",
           stress->num_workers);
    fflush(stdout);
    return 0;
}

void stress_workload_stop(stress_workload_t *stress) {
    if (!stress || stress->chid < 0) {
        return;
    }
    stress->running = 0;
    if (stress->coid >= 0) {
        MsgSendPulse(stress->coid, -1, _PULSE_CODE_MINAVAIL, 0);
    }
    for (int i = 0; i < stress->num_workers; ++i) {
        pthread_join(stress->worker_tids[i], NULL);
    }
    stress->num_workers = 0;
    if (stress->coid >= 0) {
        ConnectDetach(stress->coid);
        stress->coid = -1;
    }
    pthread_join(stress->server_tid, NULL);
    ChannelDestroy(stress->chid);
    stress->chid = -1;
}
