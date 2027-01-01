/* G474 offset applications only. The linker sizes the exact objcopy payload
 * including the initializers loaded into RAM. See bootloader/README.md. */
#if X19_APP_NODE_ID < 1 || X19_APP_NODE_ID > 3
#error "A G474 application needs a node ID in 1..3"
#endif

    .section .x19_info, "a", %progbits
    .ascii "G4"
    .byte 1
    .byte X19_APP_NODE_ID
    .word __x19_image_bytes
