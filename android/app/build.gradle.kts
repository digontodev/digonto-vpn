plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.digonto.vpn"
    compileSdk = 34

    defaultConfig {
        applicationId = "dev.digonto.vpn"
        minSdk = 29                       // Android 10: saving into Documents needs no storage permission
        targetSdk = 34
        // the version of Digonto VPN (digonto-app.json); the release workflow passes it in
        val ver = System.getenv("DG_VERSION") ?: "1.1.0"
        val v = ver.split(".").map { it.toIntOrNull() ?: 0 }
        versionCode = v.getOrElse(0) { 0 } * 10000 + v.getOrElse(1) { 0 } * 100 + v.getOrElse(2) { 0 }
        versionName = ver
    }

    signingConfigs {
        // the real key comes from GitHub secrets (ANDROID_KEYSTORE_B64 ...); without it the shared Digonto debug
        // key in keystore/ signs the APK, so every new version still installs over the old one
        create("dg") {
            val ks = System.getenv("DG_KEYSTORE")
            if (ks != null && file(ks).exists()) {
                storeFile = file(ks)
                storePassword = System.getenv("DG_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("DG_KEY_ALIAS")
                keyPassword = System.getenv("DG_KEY_PASSWORD")
            } else {
                storeFile = rootProject.file("keystore/debug.keystore")
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("dg")
        }
        debug {
            signingConfig = signingConfigs.getByName("dg")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
    packaging {
        resources.excludes += setOf("META-INF/versions/*/OSGI-INF/MANIFEST.MF", "META-INF/LICENSE*", "META-INF/NOTICE*")
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.4")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    implementation("com.github.mwiede:jsch:0.2.20")          // SSH + SFTP (pure Java): get the config from the hub
    implementation("org.bouncycastle:bcprov-jdk18on:1.78.1") // Ed25519 SSH keys for the hub login
    implementation("com.wireguard.android:tunnel:1.0.20230706") // the official WireGuard engine (userspace, VpnService)
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
