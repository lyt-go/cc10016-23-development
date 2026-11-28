# 野生动物追踪与研究系统

生态学家、野外考察队员和数据分析师共同追踪野生动物活动轨迹，记录行为观测数据，分析种群迁徙规律后按研究周期汇总报告。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 物种登记 | `species_register` | 物种档案 | 物种名称、保护等级、分布区域 |
| 追踪设备 | `tracking_device` | 设备档案 | 设备编号、设备类型、佩戴对象 |
| 位置记录 | `location_record` | 位置数据 | 设备编号、经纬度、海拔高度 |
| 行为观测 | `behavior_observe` | 观测记录 | 观测对象、行为类型、起止时间 |
| 栖息地调查 | `habitat_survey` | 调查数据 | 调查区域、植被类型、水源距离 |
| 种群普查 | `population_census` | 普查记录 | 普查区域、目标物种、调查方法 |
| 迁徙路线 | `migration_track` | 迁徙路径 | 追踪个体、起点区域、途经区域 |
| 救护记录 | `rescue_record` | 救护档案 | 救护对象、发现地点、伤病情況 |
| 遗传样本 | `genetic_sample` | 样本档案 | 样本编号、来源个体、样本类型 |
| 巡护记录 | `patrol_record` | 巡护日志 | 巡护路线、巡护人员、发现情况 |
| 影像档案 | `photo_archive` | 影像记录 | 拍摄对象、拍摄地点、影像类型 |
| 研究成果 | `research_output` | 研究产出 | 成果标题、研究主题、作者团队 |
| 威胁评估 | `threat_assessment` | 评估报告 | 评估对象、威胁类别、威胁程度 |
| 装备管理 | `equipment_mgmt` | 装备档案 | 装备名称、装备类型、购入日期 |
| 公众宣教 | `public_education` | 宣教资料 | 资料名称、宣教主题、目标受众 |
| 合作项目 | `cooperation_project` | 项目档案 | 项目名称、合作机构、项目周期 |
| 数据分析 | `data_analysis` | 分析记录 | 分析主题、数据来源、分析方法 |
| 年度总结 | `annual_summary` | 总结报告 | 报告年份、覆盖物种、主要发现 |

### 巡护替班领用

装备报修后会在 `patrol_record` 与 `equipment_mgmt` 之间排定一条可审计的替班工作，
数据保存在 `backend/app/services/patrol_shift.py`，不混入 18 个基础业务表的统计口径。
前端入口是侧栏「巡护替班领用」（`/patrol-shift`），装备管理与巡护记录页也有跳转按钮。

状态机：

```text
待安排 --签出备机--> 待送达 --班组签收--> 待交接 --领队交接--> 待出勤 --提交出勤--> 已完成
待安排 --验收合格（原装备可直接交接）--> 待交接
待送达/待交接 --原装备验收合格且备机未交付--> 待选择 --领队二选一--> 待出勤
```

关键约束：

- 报修即把原装备置为「待维修」并收回领用资格；只有验收合格回执能恢复资格。
- 报修重复提交只会合并到一个有效替班工作（同一巡护 / 同一装备都做去重）。
- 备用装备签出后是「待送达」，未由责任班组签收前不能记入巡护任务。
- 只有该巡护路段实际负责的班组可以签收/交接替换装备，其他班组会被拒绝。
- 原装备验收合格且备机已签出但未送达时，领队可选原装备上路，库管可收回未用名额。
- 同一巡护只兑现一台实际出勤设备；已完成出勤的日志保持原领用凭据，不被迟到回执改写。

接口（`/api/patrol-shift`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/patrol-shift` | 报修并排定替班（也支持 `/repair`、`/report-repair`） |
| GET | `/api/patrol-shift` | 替班工作列表，可按 `status`/`patrol_id`/`team` 过滤 |
| GET | `/api/patrol-shift/summary` | 替班工作状态统计 |
| GET | `/api/patrol-shift/by-patrol/{id}` | 按巡护查有效替班工作 |
| GET | `/api/patrol-shift/patrol/{id}/equipment` | 查巡护实际出勤装备与领用凭据 |
| GET | `/api/patrol-shift/{id}/decision` | 领队交接建议（能否按原装备上路/该收备机） |
| POST | `/api/patrol-shift/{id}/checkout-backup` | 库管签出备用装备（待送达） |
| POST | `/api/patrol-shift/{id}/sign-replacement` | 责任班组签收替换装备 |
| POST | `/api/patrol-shift/{id}/release-backup` | 库管收回未用备用名额 |
| POST | `/api/patrol-shift/{id}/acceptance` 或 `/api/patrol-shift/acceptance` | 维修组验收回执 |
| POST | `/api/patrol-shift/{id}/handover` | 领队确认交接，选择唯一实际出勤装备 |
| POST | `/api/patrol-shift/{id}/attendance` | 提交出勤，消费领用凭据并写入巡护日志 |

`patrol_record` 的「提交日志」动作会自动消费该巡护的替班工作；已交接时写入
`实际出勤装备编号`、`出勤装备来源`、`领用凭据号`、`交接回执号` 等字段。


## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载真实业务差异并维持36题位容量。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

领域：应用开发
子方向：web前端/全栈开发
