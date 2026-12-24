cmake_minimum_required(VERSION 3.20)
project(fileprobe VERSION 0.1.0 LANGUAGES C)

add_executable(fileprobe fileprobe.c)
set_target_properties(fileprobe PROPERTIES
    C_STANDARD 11
    C_STANDARD_REQUIRED ON
    C_EXTENSIONS OFF
)
if(MSVC)
    target_compile_options(fileprobe PRIVATE /W4)
else()
    target_compile_options(fileprobe PRIVATE -Wall -Wextra -Wpedantic)
endif()
if(MINGW)
    # Native wide-character entry point for Unicode fixture paths.
    target_link_options(fileprobe PRIVATE -municode)
endif()

include(CTest)
if(BUILD_TESTING)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_test(
        NAME fileprobe_acceptance
        COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/fileprobe_test.py"
            --exe "$<TARGET_FILE:fileprobe>"
            --workdir "${CMAKE_CURRENT_BINARY_DIR}"
    )
    set_tests_properties(fileprobe_acceptance PROPERTIES TIMEOUT 90)
endif()
