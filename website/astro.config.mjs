import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import sitemap from '@astrojs/sitemap';

export default defineConfig({
  site: 'https://jazzulu.github.io',
  base: '/agent-offload',
  trailingSlash: 'always',
  image: {
    service: {
      entrypoint: 'astro/assets/services/noop',
    },
  },
  integrations: [
    starlight({
      title: 'agent-offload',
      description:
        'Zero-dependency CLI-First, Host-Native Subagent & optional-MCP Brain-Hands task offloading engine for AI coding agents.',
      logo: {
        src: './src/assets/ao-logo.svg',
        alt: 'ao — agent-offload logo',
        replacesTitle: false,
      },
      favicon: '/favicon.svg',
      social: {
        github: 'https://github.com/JazzuLu/agent-offload',
      },
      defaultLocale: 'root',
      locales: {
        root: {
          label: 'English',
          lang: 'en',
        },
        zh: {
          label: '简体中文',
          lang: 'zh-CN',
        },
      },
      customCss: ['./src/styles/starlight-blueprint.css'],
      components: {
        Head: './src/components/starlight/CustomHead.astro',
        PageTitle: './src/components/starlight/CustomPageTitle.astro',
      },
      editLink: {
        baseUrl: 'https://github.com/JazzuLu/agent-offload/edit/main/',
      },
      sidebar: [
        {
          label: 'Start Here',
          translations: { 'zh-CN': '快速开始' },
          items: [
            { label: 'Overview', translations: { 'zh-CN': '文档总览' }, slug: 'docs' },
            { label: 'Quickstart (60s)', translations: { 'zh-CN': '60 秒快速安装' }, slug: 'docs/quickstart' },
            { label: 'Three Dispatch Modes', translations: { 'zh-CN': '三种派发模式' }, slug: 'docs/modes' },
            { label: 'Comparison & Recipes', translations: { 'zh-CN': '生态对比与实战配方' }, slug: 'docs/comparison' },
            { label: 'Mechanical Guardrails', translations: { 'zh-CN': '机械护栏与成本治理' }, slug: 'docs/guardrails' },
          ],
        },
        {
          label: 'Routing & Playbook',
          translations: { 'zh-CN': '路由体系与作战手册' },
          items: [
            { label: 'Brain-Hands Playbook (SKILL)', translations: { 'zh-CN': 'Brain-Hands Playbook' }, slug: 'docs/playbook' },
            { label: '4-Band Baseline & Cold Tuning', translations: { 'zh-CN': '4 档能力基线与冷路径调优' }, slug: 'docs/routing-baseline' },
            { label: '2×2 & Compatibility Matrix', translations: { 'zh-CN': '2×2 理由码与兼容矩阵' }, slug: 'docs/matrix' },
          ],
        },
        {
          label: 'Built-in Scenes',
          translations: { 'zh-CN': '内置场景规范 (7)' },
          items: [
            { label: 'Scenes Overview', translations: { 'zh-CN': '场景总览' }, slug: 'docs/scenes' },
            { label: 'research', slug: 'docs/scenes/research' },
            { label: 'exec', slug: 'docs/scenes/exec' },
            { label: 'review-diff', slug: 'docs/scenes/review-diff' },
            { label: 'check-plan', slug: 'docs/scenes/check-plan' },
            { label: 'independent-plan', slug: 'docs/scenes/independent-plan' },
            { label: 'fact-check', slug: 'docs/scenes/fact-check' },
            { label: 'fast', slug: 'docs/scenes/fast' },
          ],
        },
        {
          label: 'Architecture Specs',
          translations: { 'zh-CN': '核心架构规范 (Specs)' },
          items: [
            { label: 'Routing Intelligence & Beta Scoring', translations: { 'zh-CN': '路由智能与 Beta 评分' }, slug: 'docs/specs/routing-intelligence' },
            { label: 'Host-Native Subagent Offload', translations: { 'zh-CN': '宿主原生便宜子代理' }, slug: 'docs/specs/native-subagent-offload' },
            { label: 'Universal ACP Adapter', translations: { 'zh-CN': '通用 ACP 协议适配器' }, slug: 'docs/specs/acp-adapter' },
            { label: 'Multi-Registry Distribution', translations: { 'zh-CN': '多渠道零依赖分发' }, slug: 'docs/specs/multi-registry-distribution' },
            { label: 'Auto-Update Check', translations: { 'zh-CN': '冷路径自动更新检查' }, slug: 'docs/specs/auto-update-check' },
          ],
        },
        {
          label: 'Releases & Roadmap',
          translations: { 'zh-CN': '版本与路线图' },
          items: [
            { label: 'Changelog', translations: { 'zh-CN': '更新日志' }, slug: 'docs/changelog' },
            { label: 'Roadmap & Anti-Roadmap', translations: { 'zh-CN': '路线图与非目标清单' }, slug: 'docs/roadmap' },
          ],
        },
      ],
    }),
    sitemap({
      i18n: {
        defaultLocale: 'en',
        locales: {
          en: 'en',
          zh: 'zh-CN',
        },
      },
    }),
  ],
});
