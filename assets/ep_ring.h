/* Little-endian single producer, static storage. Feed one coherent snapshot per tick.
 * Define EP_BARRIER for your memory system, publish an uncached copy if required. */
#ifndef EP_RING_H
#define EP_RING_H
#include <stdint.h>
#ifndef EP_BARRIER
#define EP_BARRIER() __atomic_thread_fence(__ATOMIC_RELEASE)
#endif
#if EP_CHANNELS < 1 || EP_CHANNELS > 12 || EP_CAPACITY < 2 || EP_CAPACITY > 100000
#error Define EP_CHANNELS (1..12) and EP_CAPACITY (2..100000) before including ep_ring.h
#endif
typedef struct {
    uint32_t seq, tick;
    float x[EP_CHANNELS];
} ep_frame;
typedef struct {
    uint32_t magic, epoch, schema, channels, capacity, tick_hz;
    uint32_t next, count, trigger, post, left, state;
    ep_frame slots[EP_CAPACITY];
} ep_ring;
_Static_assert(sizeof(float)==4 && sizeof(ep_ring)==48+EP_CAPACITY*(8+4*EP_CHANNELS), "unexpected ABI");

/* Call with producer stopped. Use a new nonzero epoch per acquisition. */
static inline int ep_arm(volatile ep_ring *r, uint32_t epoch, uint32_t schema,
                         uint32_t tick_hz, uint32_t post) {
    if (!tick_hz || !epoch || !schema || post >= EP_CAPACITY) return 0;
    r->state = 0;
    r->magic = 0x32435045u;
    r->epoch = epoch;
    r->schema = schema;
    r->channels = EP_CHANNELS;
    r->capacity = EP_CAPACITY;
    r->tick_hz = tick_hz;
    r->next = r->count = r->left = 0;
    r->trigger = UINT32_MAX;
    r->post = post;
    EP_BARRIER();
    r->state = 1;
    return 1;
}

/* trigger is an event supplied by the application. First event wins. */
static inline void ep_push(volatile ep_ring *r, uint32_t seq, uint32_t tick,
                           const float *x, int trigger) {
    uint32_t state = r->state;
    if (state != 1 && state != 2) return;
    uint32_t i = r->next;
    r->slots[i].seq = seq;
    r->slots[i].tick = tick;
    for (unsigned k = 0; k < EP_CHANNELS; ++k) r->slots[i].x[k] = x[k];
    r->next = i+1 == EP_CAPACITY ? 0 : i+1;
    if (r->count < EP_CAPACITY) ++r->count;
    if (state == 1) {
        if (!trigger) return;
        r->trigger = i;
        r->left = r->post;
        r->state = 2;
    } else --r->left;
    if (!r->left) {
        EP_BARRIER();
        r->state = 3;
    }
}
#endif
