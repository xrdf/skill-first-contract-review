# Skill-First 合同审查系统

这是一个独立的 Python 项目，用于对中文 `docx` 合同进行分类，并按合同类别路由到对应的专属审查规则和提示词，最终生成网页结果和可交付的 `DOCX` 审查报告。

当前版本定位为本地联调和规则迭代版本：不依赖登录、权限、任务记录、文件索引等数据库功能，上传文件、解析结果和审查报告均按文件目录保存。

## 当前版本范围

- 仅支持中文 `docx` 合同
- 提供最小可用 Web 页面
- 支持基于配置的合同分类
- 支持基于类别配置的专属审查风险点
- 支持 OpenAI 兼容格式的大模型 API
- 支持文件方式保存上传文件、解析结果和审查结果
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

当前 `data/categories/` 下的 30 个类别均已配置 `review_enabled: true`，分类后会加载对应类别的风险点和审查要点，不再使用所有合同共用一套固定审查维度。每个类别的规则内容以对应 YAML 文件为准，后续新增类别时继续沿用同一配置结构。

### 当前分类与审查工作方式

系统按以下流程处理一份合同：

1. 文档解析：读取 DOCX 的段落和表格文本，并保留可用于定位的标题、章节和证据片段
2. 规则召回：优先读取合同标题、前文、类别别名、分类关键词和主要条款，从全部类别中召回 Top N 候选
3. 模型复判：配置真实模型 API 时，只在召回候选中做最终类别判断；未配置时使用规则分类结果
4. 专属审查：加载命中类别的风险组和风险点，按风险点提供合同证据给模型审查，不同合同类别使用不同审查维度
5. 结果归纳：输出命中风险、条款不完整、未见明显风险、信息不足和不适用等状态，并生成修改建议和修改示例
6. 结果交付：网页展示审查结果，同时生成 `review_report.docx`

审查提示词要求模型遵循以下判定边界：合同中已经存在相关条款但细节不足时优先判为“条款不完整”，只有确实没有可判断正文时才判为“信息不足”；未发现明显问题的风险点也要明确输出“未见明显风险”。审查立场固定为苏州农商银行。

如果没有配置模型 API，则会退回到规则分类结果。

### 当前分类配置与审查配置的关系

- 所有 YAML 类别配置都会参与分类
- 只有 `review_enabled: true` 的类别才会进入专属审查
- 新增类别时可以先只做分类，不必一次性补全审查规则
- 这是当前版本的主策略：先把“分类识别”做稳，再逐类补充专属审查能力

## 项目目录说明

- `app/`：FastAPI 应用、接口路由、合同解析、分类编排、审查编排、报告生成
- `data/categories/`：合同类别配置、分类描述、分类关键词、风险组、风险点与审查要点，是分类和审查的主要规则来源
- `reports/templates/`：报告模板相关资源
- `results/`：每次运行生成的结果目录
- `uploads/`：上传文件目录
- `sample_contracts/`：联调合同样本；`sample_contracts/simulated_test_contracts/` 下有 6 份不同类型的模拟合同
- `scripts/`：本地环境初始化、启动和测试样本生成脚本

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

上传流程：在首页选择一份 `.docx` 文件，点击开始审查；完成后页面会跳转到 `/results/{run_id}`，可查看分类、风险点、证据和修改建议，并下载 `review_report.docx`。

也可以直接通过接口上传：

```bash
curl -F "file=@sample_contracts/simulated_test_contracts/测试01-同业借款协议.docx" \
  http://127.0.0.1:8000/review
```

## 环境变量说明

项目根目录下已经提供本地 `.env` 文件，常用配置如下：

- `APP_HOST`：服务监听地址
- `APP_PORT`：服务端口
- `APP_RELOAD`：是否开启热重载，默认建议为 `false`
- `RESULTS_ROOT`：审查结果输出目录
- `UPLOADS_ROOT`：上传文件保存目录
- `LLM_API_BASE`：大模型接口地址
- `LLM_API_KEY`：大模型接口密钥
- `LLM_MODEL`：大模型名称
- `LLM_TIMEOUT_SECONDS`：模型调用超时时间

不要把真实 API 密钥提交到 GitHub。建议只在本地 `.env` 中填写密钥；`.env.example` 只保留空配置模板。

## 关于模型配置

如果 `LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL` 为空：

- 系统仍然可以启动
- 合同仍然可以完成分类
- 详细风险审查会输出占位结果，不会调用真实模型

如果填写了真实模型配置：

- 系统会以 OpenAI 兼容格式调用 `${LLM_API_BASE}/chat/completions`
- 分类阶段会使用模型在规则召回候选中复判
- 审查阶段会按合同类别、风险组和风险点调用专属审查提示词
- 输出真实的逐项风险审查结果

模型请求使用 `Authorization: Bearer <LLM_API_KEY>`，请求体包含 `model` 和 `messages` 字段。`LLM_API_BASE` 应填写服务商的 v1 基础地址，不要重复拼接 `/chat/completions`。

## 当前实现状态

目前已经完成的核心能力包括：

- 合同上传页面
- `docx` 合同解析
- 类别配置动态加载
- 30 类合同分类与类别配置
- 规则召回 + 模型复判的两段式分类
- 30 类合同的类别专属风险组和审查要点配置
- 按风险组批量调用模型，降低整体审查时长
- 证据片段、章节标题和风险点关联
- “命中风险 / 条款不完整 / 未见明显风险 / 信息不足 / 不适用”状态输出
- 审查结果页面展示
- `DOCX` 审查报告导出
- 6 份不同类型模拟合同的联调样本

## 后续扩展方式

如果后面要新增新的合同类别，主路径如下：

1. 在 `data/categories/` 下新增一个 YAML 配置文件
2. 补充该类别的名称、别名、分类描述、关键词、主要条款、风险组、风险点和审查要点
3. 分类规则稳定后将 `review_enabled` 设为 `true`
4. 使用该类别的真实合同样本进行分类和审查回归测试

当前分类器和审查编排器会动态读取这些类别配置，不需要在代码里为每个新类别单独硬编码分类分支。审查规则不会被统一模板覆盖，新增类别只需增加自己的配置和风险点。
