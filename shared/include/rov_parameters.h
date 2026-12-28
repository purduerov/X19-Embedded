/**
 * @file rov_parameters.h
 * @brief Authoritative system parameters, timing intervals, physical bounds, and safety limits.
 * @organization Purdue ROV
 */

#ifndef ROV_PARAMETERS_H
#define ROV_PARAMETERS_H

#ifdef __cplusplus
extern "C" {
#endif

/* ========================================================================== */
/* VEHICLE ELECTRICAL & POWER ENVELOPE PARAMETERS                             */
/* ========================================================================== */
#define ROV_TETHER_NOMINAL_VOLTAGE_V (48.0f)
#define ROV_TETHER_MAX_CURRENT_A     (25.0f)
#define ROV_TETHER_MAX_POWER_W       (1200.0f)

#define ROV_LOGIC_RAIL_VOLTAGE_V     (5.2f)
#define ROV_LOGIC_RAIL_MAX_POWER_W   (50.0f)
#define ROV_LOGIC_RAIL_MAX_CURRENT_A (9.6f)

#define ROV_NUM_12V_BRICKS      (4)
#define ROV_BRICK_MAX_POWER_W   (300.0f)
#define ROV_BRICK_MAX_CURRENT_A (25.0f)
#define ROV_THRUSTERS_PER_BRICK (2)

/* Thruster current software cap (12.5A per thruster = 150W per thruster) */
#define ROV_THRUSTER_MAX_CURRENT_A (12.5f)
#define ROV_THRUSTER_MAX_POWER_W   (150.0f)

/* ========================================================================== */
/* THRUSTER PWM BOUNDS & TIMING PARAMETERS                                    */
/* ========================================================================== */
#define ROV_NUM_THRUSTERS    (8)
#define ROV_PWM_STOP_US      (1500)
#define ROV_PWM_MIN_US       (1000)
#define ROV_PWM_MAX_US       (2000)
#define ROV_PWM_DEADBAND_US  (25)
#define ROV_PWM_FREQUENCY_HZ (400)

#define ROV_THROTTLE_STOP               (0)
#define ROV_THROTTLE_MIN                (-1000)
#define ROV_THROTTLE_MAX                (1000)
#define ROV_THRUSTER_SLEW_UNITS_PER_SEC (600)

/* 1 kHz Slew-Rate Ramping Rate (us per millisecond) */
#define ROV_PWM_MAX_SLEW_RATE_US_PER_MS (2)

/* Exponential response curve coefficient (0.0 = linear, 1.0 = full cubic) */
#define ROV_PWM_EXPO_FACTOR (0.65f)

/* ========================================================================== */
/* PNEUMATIC ACTUATION PARAMETERS                                             */
/* ========================================================================== */
#define ROV_NUM_SOLENOIDS         (5)  /* SMC SY3400-6U1-NA */
#define ROV_NUM_SOLENOID_CHANNELS (10) /* 2 discrete MOSFET channels per valve */

/* ========================================================================== */
/* CAN FD BUS TIMING & BITRATES                                               */
/* ========================================================================== */
#define ROV_CAN_ARBITRATION_BITRATE_BPS (1000000) /* 1 Mbps */
#define ROV_CAN_DATA_BITRATE_BPS        (4000000) /* 4 Mbps (exact 144 MHz / 36 TQ on STM32C542) */
#define ROV_CAN_MAX_PAYLOAD_BYTES       (64)

/* ========================================================================== */
/* TELEMETRY STREAMING FREQUENCIES & TIMEOUTS                                 */
/* ========================================================================== */
#define ROV_NAV_TELEMETRY_FREQ_HZ     (100)
#define ROV_ENV_TELEMETRY_FREQ_HZ     (10)
#define ROV_POWER_TELEMETRY_FREQ_HZ   (20)
#define ROV_USB_HUB_TELEMETRY_FREQ_HZ (5)

#define ROV_HEARTBEAT_TIMEOUT_MS    (250)
#define ROV_WATCHDOG_TIMEOUT_MS     (150)
#define ROV_I2C_RECOVERY_TIMEOUT_MS (10)
#define ROV_SENSOR_INIT_RETRY_MS    (5000U)

/* ========================================================================== */
/* TIME SYNCHRONIZATION & LATENCY CALCULATION PARAMETERS                      */
/* ========================================================================== */
#define ROV_TIME_SYNC_MASTER_FREQ_HZ       (10)   /* Master time broadcast rate (10 Hz) */
#define ROV_TIME_SYNC_TIMEOUT_MS           (1000) /* Timeout before dropping sync lock (1000 ms) */
#define ROV_TIME_SYNC_DEFAULT_DELAY_US     (45)   /* Nominal CAN FD 1M/5M bus delay (45 us) */
#define ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP (50)   /* Maximum slew adjustment per step (50 us) */
#define ROV_TIME_SYNC_MAX_JITTER_US        (250)  /* Maximum tolerable CAN FD jitter */

/* ========================================================================== */
/* FLASH MEMORY & BOOTLOADER PARTITIONS                                       */
/* ========================================================================== */
#define ROV_FLASH_BASE_ADDR             (0x08000000)
#define ROV_FLASH_BOOTLOADER_SIZE_BYTES (0x4000)     /* 16 KB Sector 0 */
#define ROV_FLASH_APP_START_ADDR        (0x08004000) /* Sector 1 Vector Table */

/* ========================================================================== */
/* BACKWARD COMPATIBILITY ALIASES (X19 Vehicle Profile)                       */
/* ========================================================================== */
#define X19_TIME_SYNC_MASTER_FREQ_HZ       ROV_TIME_SYNC_MASTER_FREQ_HZ
#define X19_TIME_SYNC_TIMEOUT_MS           ROV_TIME_SYNC_TIMEOUT_MS
#define X19_TIME_SYNC_DEFAULT_DELAY_US     ROV_TIME_SYNC_DEFAULT_DELAY_US
#define X19_TIME_SYNC_MAX_SLEW_US_PER_STEP ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP
#define X19_TIME_SYNC_MAX_JITTER_US        ROV_TIME_SYNC_MAX_JITTER_US
#define X19_TETHER_NOMINAL_VOLTAGE_V       ROV_TETHER_NOMINAL_VOLTAGE_V
#define X19_TETHER_MAX_CURRENT_A           ROV_TETHER_MAX_CURRENT_A
#define X19_TETHER_MAX_POWER_W             ROV_TETHER_MAX_POWER_W
#define X19_LOGIC_RAIL_VOLTAGE_V           ROV_LOGIC_RAIL_VOLTAGE_V
#define X19_LOGIC_RAIL_MAX_POWER_W         ROV_LOGIC_RAIL_MAX_POWER_W
#define X19_LOGIC_RAIL_MAX_CURRENT_A       ROV_LOGIC_RAIL_MAX_CURRENT_A
#define X19_NUM_12V_BRICKS                 ROV_NUM_12V_BRICKS
#define X19_BRICK_MAX_POWER_W              ROV_BRICK_MAX_POWER_W
#define X19_BRICK_MAX_CURRENT_A            ROV_BRICK_MAX_CURRENT_A
#define X19_THRUSTERS_PER_BRICK            ROV_THRUSTERS_PER_BRICK
#define X19_THRUSTER_MAX_CURRENT_A         ROV_THRUSTER_MAX_CURRENT_A
#define X19_THRUSTER_MAX_POWER_W           ROV_THRUSTER_MAX_POWER_W
#define X19_NUM_THRUSTERS                  ROV_NUM_THRUSTERS
#define X19_PWM_STOP_US                    ROV_PWM_STOP_US
#define X19_PWM_MIN_US                     ROV_PWM_MIN_US
#define X19_PWM_MAX_US                     ROV_PWM_MAX_US
#define X19_PWM_DEADBAND_US                ROV_PWM_DEADBAND_US
#define X19_PWM_FREQUENCY_HZ               ROV_PWM_FREQUENCY_HZ
#define X19_PWM_MAX_SLEW_RATE_US_PER_MS    ROV_PWM_MAX_SLEW_RATE_US_PER_MS
#define X19_PWM_EXPO_FACTOR                ROV_PWM_EXPO_FACTOR
#define X19_NUM_SOLENOIDS                  ROV_NUM_SOLENOIDS
#define X19_NUM_SOLENOID_CHANNELS          ROV_NUM_SOLENOID_CHANNELS
#define X19_CAN_ARBITRATION_BITRATE_BPS    ROV_CAN_ARBITRATION_BITRATE_BPS
#define X19_CAN_DATA_BITRATE_BPS           ROV_CAN_DATA_BITRATE_BPS
#define X19_CAN_MAX_PAYLOAD_BYTES          ROV_CAN_MAX_PAYLOAD_BYTES
#define X19_NAV_TELEMETRY_FREQ_HZ          ROV_NAV_TELEMETRY_FREQ_HZ
#define X19_ENV_TELEMETRY_FREQ_HZ          ROV_ENV_TELEMETRY_FREQ_HZ
#define X19_POWER_TELEMETRY_FREQ_HZ        ROV_POWER_TELEMETRY_FREQ_HZ
#define X19_USB_HUB_TELEMETRY_FREQ_HZ      ROV_USB_HUB_TELEMETRY_FREQ_HZ
#define X19_HEARTBEAT_TIMEOUT_MS           ROV_HEARTBEAT_TIMEOUT_MS
#define X19_WATCHDOG_TIMEOUT_MS            ROV_WATCHDOG_TIMEOUT_MS
#define X19_I2C_RECOVERY_TIMEOUT_MS        ROV_I2C_RECOVERY_TIMEOUT_MS
#define X19_FLASH_BASE_ADDR                ROV_FLASH_BASE_ADDR
#define X19_FLASH_BOOTLOADER_SIZE_BYTES    ROV_FLASH_BOOTLOADER_SIZE_BYTES
#define X19_FLASH_APP_START_ADDR           ROV_FLASH_APP_START_ADDR

#ifdef __cplusplus
}
#endif

#endif /* ROV_PARAMETERS_H */
