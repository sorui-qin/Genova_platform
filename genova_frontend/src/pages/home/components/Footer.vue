<template>
  <footer class="home-footer">
    <div class="home-container">
      <div class="home-footer-row">
        <section class="home-footer-column" :aria-label="$t('platform.homeAbout')">
          <div class="home-footer-heading">
            <div class="home-logo">
              <img :src="genovaLogo" alt="Genova" />
            </div>
          </div>
          <p>{{ $t('platform.homeAboutDescription') }}</p>
        </section>
        <section class="home-footer-column">
          <div class="home-footer-heading">
            <h2>{{ $t('platform.homeProjectLinks') }}</h2>
          </div>
          <a class="home-footer-link" href="https://github.com/sorui-qin/Genova_platform" target="_blank" rel="noopener noreferrer">GitHub</a>
        </section>
        <section class="home-footer-column">
          <div class="home-footer-heading">
            <h2>{{ $t('platform.contact') }}</h2>
          </div>
          <a class="home-footer-link" href="mailto:ruiqin2001@zju.edu.cn">ruiqin2001@zju.edu.cn</a>
        </section>
      </div>
      <div class="home-footer-legal">
        <p>{{ $t('platform.homeCopyright', { team: $t('platform.homeResearchGroup') }) }}</p>
        <a class="home-footer-link" href="https://github.com/sorui-qin/Genova_platform/blob/main/LICENSE" target="_blank" rel="noopener noreferrer">{{ $t('platform.homePlatformLicense') }}</a>
      </div>
    </div>
  </footer>
</template>

<script setup lang="ts">
const genovaLogo = `${import.meta.env.BASE_URL}genova-logo.svg`
</script>
