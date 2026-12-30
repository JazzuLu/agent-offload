import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import sitemap from '@astrojs/sitemap';

export default defineConfig({
  site: 'https://agentoffload.dev',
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
        Header: './src/components/starlight/CustomHeader.astro',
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
            { label: 'Quickstart & Host Setup', translations: { 'zh-CN': '快速上手与宿主配置' }, slug: 'docs/quickstart' },
            { label: 'Three Dispatch Modes', translations: { 'zh-CN': '三种派发模式' }, slug: 'docs/modes' },
            { label: 'Best Practices & Workflows', translations: { 'zh-CN': '最佳实践与日常工作流' }, slug: 'docs/workflows' },
          ],
        },
        {
          label: 'Reference',
          translations: { 'zh-CN': '使用参考' },
          items: [
            { label: 'CLI Command Reference', translations: { 'zh-CN': 'CLI 命令速查手册' }, slug: 'docs/cli-reference' },
            { label: '2×2 & Compatibility Matrix', translations: { 'zh-CN': '2×2 理由码与兼容矩阵' }, slug: 'docs/matrix' },
            { label: 'Mechanical Guardrails', translations: { 'zh-CN': '机械护栏与成本治理' }, slug: 'docs/guardrails' },
            { label: 'Troubleshooting & Error Codes', translations: { 'zh-CN': '排障与护栏码手册' }, slug: 'docs/troubleshooting' },
          ],
        },
        {
          label: 'Built-in Scenes (8)',
          translations: { 'zh-CN': '内置场景规范 (8)' },
          items: [
            { label: 'Scenes Overview', translations: { 'zh-CN': '场景总览' }, slug: 'docs/scenes' },
            { label: 'research', slug: 'docs/scenes/research' },
            { label: 'exec', slug: 'docs/scenes/exec' },
            { label: 'review-diff', slug: 'docs/scenes/review-diff' },
            { label: 'check-plan', slug: 'docs/scenes/check-plan' },
            { label: 'independent-plan', slug: 'docs/scenes/independent-plan' },
            { label: 'ux-ui-review', slug: 'docs/scenes/ux-ui-review' },
            { label: 'fact-check', slug: 'docs/scenes/fact-check' },
            { label: 'fast', slug: 'docs/scenes/fast' },
          ],
        },
        {
          label: 'Architecture & Guides',
          translations: { 'zh-CN': '架构与选型' },
          items: [
            { label: 'Architecture Overview', translations: { 'zh-CN': '系统架构与冷热路径' }, slug: 'docs/architecture' },
            { label: '4-Band Baseline & Cold Tuning', translations: { 'zh-CN': '4 档能力基线与冷路径调优' }, slug: 'docs/routing-baseline' },
            { label: 'Comparison & Benchmarks', translations: { 'zh-CN': '生态对比与实测基准' }, slug: 'docs/comparison' },
            { label: 'Agent Skill Playbook', translations: { 'zh-CN': 'Agent 作战手册 (SKILL)' }, slug: 'docs/playbook' },
          ],
        },
        {
          label: 'Plugin Ecosystem',
          translations: { 'zh-CN': '插件生态与市场' },
          items: [
            { label: 'Plugin Architecture', translations: { 'zh-CN': '插件系统架构与质量门禁' }, slug: 'docs/plugins' },
            { label: 'Personal Agents & Quotas', translations: { 'zh-CN': 'Personal Agent 与额度闭环' }, slug: 'docs/plugins/personal-agents' },
            { label: 'Specialist Roles & Review Loop', translations: { 'zh-CN': '专家角色与 Review Loop' }, slug: 'docs/plugins/roles-and-review-loop' },
            { label: 'Marketplace Rules & Ratings', translations: { 'zh-CN': '市场治理规则与评分' }, slug: 'docs/plugins/marketplace-rules' },
            { label: 'Authoring Guide', translations: { 'zh-CN': '第三方插件开发指南' }, slug: 'docs/plugins/authoring' },
          ],
        },
        {
          label: 'Releases',
          translations: { 'zh-CN': '版本与路线图' },
          items: [
            { label: 'Roadmap & Anti-Roadmap', translations: { 'zh-CN': '路线图与非目标清单' }, slug: 'docs/roadmap' },
            { label: 'Changelog', translations: { 'zh-CN': '更新日志' }, slug: 'docs/changelog' },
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
