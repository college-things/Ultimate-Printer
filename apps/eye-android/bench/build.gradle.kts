// The plotter's part of the app on a computer, for tests/test_pixel_plotter.py.
plugins {
    id("org.jetbrains.kotlin.jvm")
    application
}
kotlin { jvmToolchain(21) }
sourceSets.main {
    kotlin.srcDir("src")
    kotlin.srcDir("../app/src/main/java")
    kotlin.include("Bench.kt", "**/Plotter.kt")
}
dependencies { implementation("org.json:json:20240303") }
application { mainClass.set("BenchKt") }
