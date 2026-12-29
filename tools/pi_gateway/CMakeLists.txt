add_executable(pi_gateway
    main.cpp
    transport.cpp
)

target_include_directories(pi_gateway PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../../shared/include
)

# Some Apple Command Line Tools installations omit the SDK's libc++ headers
# from the default search path. Only repair that case for the native gateway.
if(APPLE AND NOT CMAKE_CROSSCOMPILING AND CMAKE_CXX_COMPILER_ID STREQUAL "AppleClang")
    include(CheckIncludeFileCXX)
    check_include_file_cxx(algorithm X19_HAS_CXX_ALGORITHM)
    if(NOT X19_HAS_CXX_ALGORITHM)
        set(sdk "${CMAKE_OSX_SYSROOT}")
        if(NOT IS_ABSOLUTE "${sdk}")
            if(NOT sdk)
                set(sdk macosx)
            endif()
            execute_process(COMMAND xcrun --sdk "${sdk}" --show-sdk-path
                OUTPUT_VARIABLE sdk OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
        endif()
        if(EXISTS "${sdk}/usr/include/c++/v1/algorithm")
            # Keep C and C++ headers on the same SDK when another Clang
            # installation reads this target's compile_commands.json.
            if(NOT CMAKE_OSX_SYSROOT)
                target_compile_options(pi_gateway PRIVATE -isysroot "${sdk}")
            endif()
            target_include_directories(pi_gateway SYSTEM PRIVATE "${sdk}/usr/include/c++/v1")
        endif()
    endif()
endif()

target_link_libraries(pi_gateway PRIVATE
    rov_shared
)

if(WIN32)
    target_link_libraries(pi_gateway PRIVATE ws2_32)
    if(MINGW)
        target_link_options(pi_gateway PRIVATE -static)
    endif()
endif()

if(NOT WIN32 OR MINGW)
    target_link_libraries(pi_gateway PRIVATE m)
endif()
