plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.ultimateprinter.eye"
    compileSdk = 35

    defaultConfig {
        applicationId = "dev.ultimateprinter.eye"
        minSdk = 31
        targetSdk = 35
        versionCode = 2
        versionName = "1.1"
    }
    buildFeatures { buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}
// No libraries: the platform's own camera, socket and view classes are enough.
