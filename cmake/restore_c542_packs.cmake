# Restore only the unmodified vendor sources needed by the checked-in C542 preset.
# Run explicitly on a clean checkout. Never replace a developer's generated tree.
cmake_minimum_required(VERSION 3.30)
set(board "${CMAKE_CURRENT_LIST_DIR}/../boards/stm32c5_mx2")
if(NOT DEFINED PACK_CACHE)
    set(PACK_CACHE "${board}/build/packs")
endif()
file(MAKE_DIRECTORY "${PACK_CACHE}")
file(READ "${board}/stm32c5_mx2.ioc2" config)

function(prepare_pack pack directory sha256)
    string(FIND "${config}" "\"packName\": \"STMicroelectronics.${pack}\"" pos)
    if(pos EQUAL -1)
        message(FATAL_ERROR "Pack ${pack} no longer matches the CubeMX2 project")
    endif()
    set(destination "${board}/${directory}")
    if(EXISTS "${destination}")
        message(FATAL_ERROR "Refusing to overwrite ${destination}. Use a clean checkout.")
    endif()
    set(archive "${PACK_CACHE}/${pack}.pack")
    file(DOWNLOAD "https://developer.st.com/st-pack-server/api/v1/pack/STMicroelectronics.${pack}.pack"
        "${archive}" EXPECTED_HASH "SHA256=${sha256}" TLS_VERIFY ON TIMEOUT 120)
    set(packs ${packs} "${archive}" PARENT_SCOPE)
    set(destinations ${destinations} "${destination}" PARENT_SCOPE)
endfunction()

prepare_pack(CMSIS.6.4.0 arch/cmsis 8d7b4500be157848b6c14b9388e546e3927e01cec02463df287b534ba7ead4ff)
prepare_pack(stm32c5xx_dfp.2.2.0 stm32c5xx_dfp adc49b14e7304f23876a23359674af1fbede462a9feef2f62c6f43ad303828af)
prepare_pack(stm32c5xx_hal_drivers.2.2.0 stm32c5xx_drivers c7772dabc5b27d84c6dd4c55ad9168d97c32bc2e0fde55b1d8a291df4f8151fc)
prepare_pack(syscalls.2.0.2 utilities/syscalls 23dbf02556fb11de6c2759e6de1d593a8ec76d8aeed82666395270c6316bc0f4)

# Validate all four downloads before writing any source directories.
foreach(archive destination IN ZIP_LISTS packs destinations)
    file(ARCHIVE_EXTRACT INPUT "${archive}" DESTINATION "${destination}")
endforeach()
