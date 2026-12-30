#ifndef SIL_VEHICLE_H
#define SIL_VEHICLE_H

#include <stdint.h>

typedef struct {
    const char *name;
    uint8_t can_node_id;
    void (*init)(void);
    void (*step)(void);
} sil_node_t;

int sil_vehicle_node_count(void);
const sil_node_t *sil_vehicle_node(int idx);
/* Restore the bridge's nominal sensors, physics, buses and node state. */
void sil_vehicle_reset_all(void);
/* Advance each node once in registry order. The caller advances the clock. */
void sil_vehicle_step_all(void);

#endif /* SIL_VEHICLE_H */
