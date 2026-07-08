# Skill-First 合同审查系统

这是一个独立的 Python 项目，用于对中文 `docx` 合同进行分类，并按合同类别路由到对应的审查策略，最终生成可交付的 `DOCX` 审查报告。

## 当前版本范围

- 仅支持中文 `docx` 合同
- 提供最小可用 Web 页面
- 支持基于配置的合同分类
- 支持文件方式保存审查结果
- 支持统一的 `DOCX` 报告导出

### 当前可分类的合同类别

- `interbank_loan`：同业借款类协议
- `interbank_deposit`：存放同业类协议
- `fund_supervision`：资金监管类协议
- `performance_advance_payment_guarantee`：履约保函、预付款保函
- `bid_bond`：投标保函
- `quality_guarantee`：质量保函
- `forfaiting_master_agreement`：福费廷总协议
- `factoring_contract`：保理合同
- `supply_chain_finance_contract`：供应链金融合同
- `syndicated_loan_front_docs`：银团贷款前端文件
- `syndicated_loan_master_contract`：银团贷款主合同
- `syndicated_loan_guarantee_contract`：银团贷款担保合同
- `procurement_contract`：采购类合同
- `training_contract`：培训类合同
- `maintenance_contract`：维保类合同
- `technology_contract`：技术类合同
- `technology_consulting_contract`：技术咨询类合同
- `technology_development_contract`：技术开发类合同
- `technology_service_outsourcing_contract`：技术服务外包合同
- `advertising_publication_contract`：广告发布类合同
- `advertising_design_production_contract`：广告设计制作类合同
- `graphic_design_contract`：平面设计类合同
- `digital_marketing_promotion_agreement`：网络营销推广类合作协议
- `copyright_portrait_contract`：涉及著作权、肖像权类合同
- `confidentiality_contract`：保密类合同
- `agency_contract`：代理类合同
- `general_service_contract`：服务类合同
- `canteen_operation_contract`：食堂承包类合同
- `security_service_contract`：安保服务类合同
- `labor_outsourcing_contract`：劳务外包合同

当前共支持 `30` 类合同分类。

### 当前已接入专属审查的合同类别

- `interbank_loan`：同业借款类协议
- `interbank_deposit`：存放同业类协议
- `fund_supervision`：资金监管类协议（已预留分类配置，审查规则可继续补强）

### 当前分类器工作方式

当前分类器不是简单的全文关键词匹配，而是分两步完成：

1. 规则召回：优先读取合同标题、前文、别名、分类关键词、主要条款，先从全部类别中召回 Top N 候选
2. 模型复判：如果已配置真实模型 API，则只在召回候选中做最终分类判断

如果没有配置模型 API，则会退回到规则分类结果。

### 当前分类配置与审查配置的关系

- 所有 YAML 类别配置都会参与分类
- 只有 `review_enabled: true` 的类别才会进入专属审查
- 新增类别时可以先只做分类，不必一次性补全审查规则
- 这是当前版本的主策略：先把“分类识别”做稳，再逐类补充专属审查能力

## 项目目录说明

- `app/`：FastAPI 应用、接口路由、合同解析、分类编排、审查编排、报告生成
- `data/categories/`：合同类别配置、分类描述、风险点与审查要点
- `reports/templates/`：报告模板相关资源
- `results/`：每次运行生成的结果目录
- `uploads/`：上传文件目录

## 本地启动

### 1. 初始化环境

```bash
./scripts/bootstrap_local.sh
```

这个脚本会完成以下操作：

- 创建本地虚拟环境 `.venv`
- 安装项目依赖
- 在不存在 `.env` 时自动复制一份默认配置

### 2. 启动服务

```bash
./scripts/start_local.sh
```

### 3. 打开页面

- 首页：`http://127.0.0.1:8000`
- 健康检查：`http://127.0.0.1:8000/health`

## 环境变量说明

项目根目录下已经提供本地 `.env` 文件，常用配置如下：

- `APP_HOST`：服务监听地址
- `APP_PORT`：服务端口
- `RESULTS_ROOT`：审查结果输出目录
- `UPLOADS_ROOT`：上传文件保存目录
- `LLM_API_BASE`：大模型接口地址
- `LLM_API_KEY`：大模型接口密钥
- `LLM_MODEL`：大模型名称
- `LLM_TIMEOUT_SECONDS`：模型调用超时时间

## 关于模型配置

如果 `LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL` 为空：

- 系统仍然可以启动
- 合同仍然可以完成分类
- 详细风险审查会输出占位结果，不会调用真实模型

如果填写了真实模型配置：

- 系统会调用外部模型 API
- 按合同类别进入对应审查流程
- 输出真实的逐项风险审查结果

## 当前实现状态

目前已经完成的核心能力包括：

- 合同上传页面
- `docx` 合同解析
- 类别配置动态加载
- 30 类合同分类底座
- 规则召回 + 模型复判的两段式分类
- 同业借款类协议审查
- 存放同业类协议审查
- 资金监管类协议分类接入
- 审查结果页面展示
- `DOCX` 审查报告导出

## 已完成的分类联调样本

目前已用真实合同样本完成过分类验证的典型案例包括：

- `百融AI服务协议` -> `技术服务外包合同`
- `保密协议` -> `保密类合同`
- `保修期保函 / 履约保函` -> `履约保函、预付款保函`

## 后续扩展方式

如果后面要新增新的合同类别，主路径如下：

1. 在 `data/categories/` 下新增一个 YAML 配置文件
2. 补充该类别的名称、别名、分类描述、关键词、主要条款、风险点和审查要点
3. 根据需要决定是否开启 `review_enabled`

当前分类器会动态读取这些类别配置，不需要在代码里为每个新类别单独硬编码分类分支。

建议后续按这个顺序推进：

1. 继续积累各类别真实合同样本，优先做分类准确率回归测试
2. 为低置信度分类增加人工确认机制
3. 按业务优先级逐类开启 `review_enabled`
4. 为每个类别补充专属风险点、审查依据和修改建议生成策略
