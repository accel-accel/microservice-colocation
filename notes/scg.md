# Online Boutique 服务调用图（SCG）

> 来源：microservices-demo commit c7cb6d5b 源码静态分析（tracing 未开启）。边权 = 单次 HTTP 请求触发的 RPC 次数，不是实测流量。
> k = 购物车中不同商品的条目数（products.json 共 9 个商品）。
> 路由见 frontend/main.go:150-163。

## 1. 调用表

| 边 | 调用位置 文件:函数:行号 | RPC | GET /product | GET /cart | POST /cart | POST /cart/checkout |
|---|---|---|---|---|---|---|
| fe→productcatalog | frontend/rpc.go:getProduct:52 | GetProduct | 1+5=6 | min(5,9−k)+k | 1 | min(5,9) = 5 |
| fe→productcatalog | frontend/rpc.go:getProducts:46 | ListProducts | 0 | 0 | 0 | 0 |
| fe→currency | frontend/rpc.go:getCurrencies:31 | GetSupportedCurrencies | 1 | 1 | 0 | 1 |
| fe→currency | frontend/rpc.go:convertCurrency:81 | Convert | 1 | 1+k | 0 | 0 |
| fe→cart | frontend/rpc.go:getCart:58 | GetCart | 1 | 1 | 0 | 0 |
| fe→cart | frontend/rpc.go:insertCart:68 | AddItem | 0 | 0 | 1 | 0 |
| fe→recommendation | frontend/rpc.go:getRecommendations:100 | ListRecommendations | 1 | 1 | 0 | 1 |
| fe→ad | frontend/rpc.go:getAd:123（经 handlers.go:chooseAd:528） | GetAds | 1 | 0 | 0 | 0 |
| fe→shipping | frontend/rpc.go:getShippingQuote:88 | GetQuote | 0 | 1 | 0 | 0 |
| fe→checkout | frontend/handlers.go:placeOrderHandler:354 | PlaceOrder | 0 | 0 | 0 | 1 |
| recommendation→productcatalog | recommendationservice/recommendation_server.py:ListRecommendations:73 | ListProducts | 1 | 1 | 0 | 1 |
| cart→redis-cart | cartservice/src/cartstore/RedisCartStore.cs（GetCartAsync:90 GET；AddItemAsync:40 GET + :60 SET；EmptyCartAsync:75 SET） | GET/SET | 1 | 1 | 2 | 1（checkout 的 GetCart）+ 1（EmptyCart）= 2 |
| checkout→cart | checkoutservice/main.go:getUserCart:325 / emptyUserCart:333 | GetCart / EmptyCart | 0 | 0 | 0 | 1+1 = 2 |
| checkout→productcatalog | checkoutservice/main.go:prepOrderItems:344 | GetProduct | 0 | 0 | 0 | k |
| checkout→currency | checkoutservice/main.go:convertCurrency:360（由 :348 每条目调用一次，由 :302 为运费调用一次） | Convert | 0 | 0 | 0 | k+1 |
| checkout→shipping | checkoutservice/main.go:quoteShipping:314 / shipOrder:387 | GetQuote / ShipOrder | 0 | 0 | 0 | 1+1 = 2 |
| checkout→payment | checkoutservice/main.go:chargeCard:370 | Charge | 0 | 0 | 0 | 1 |
| checkout→email | checkoutservice/main.go:sendOrderConfirmation:380 | SendOrderConfirmation | 0 | 0 | 0 | 1 |

说明：
- `getProducts`（ListProducts）只有首页 homeHandler:67 调用，三种行为都不经过首页，所以都是 0。
- `avoidNoopCurrencyConversionRPC = false`（rpc.go:27），所以币种相同（USD→USD）也会发起 Convert RPC。
- GET /product 的推荐：recommendation 排除当前商品后，从剩下的 8 个中返回 min(5,8)=5 个，frontend 对每个 id 调一次 GetProduct（rpc.go:107）。模板只显示前 4 个（rpc.go:114），但 5 次 RPC 都会发出。
- GET /cart 的推荐：排除购物车中的 k 个商品，返回 min(5,9−k) 个。
- POST /cart/checkout 的推荐：传入的 product_ids 是 nil（handlers.go:378），所以返回 min(5,9)=5 个。
- ad、currency、email、payment、shipping、productcatalog 没有出向业务 RPC（已用 grep 核对 `_ADDR`/`insecure_channel`/client 构造；emailservice/email_client.py 是测试客户端）。
- getAd 设置了 100ms 超时（rpc.go:120），失败时只记 warn，不影响页面。

## 2. 三种用户行为的子图

### 2.1 BrowseProduct：GET /product/&lt;id&gt;（handlers.go:productHandler:144）

涉及 7 个服务：frontend、productcatalog、currency、cart、redis-cart、recommendation、ad。每次请求共 13 次 RPC/Redis 操作。

```mermaid
graph LR
  frontend -->|6| productcatalog
  frontend -->|2| currency
  frontend -->|1| cart
  cart -->|1| redis-cart
  frontend -->|1| recommendation
  recommendation -->|1| productcatalog
  frontend -->|1| ad
```

### 2.2 ViewCart：GET /cart（handlers.go:viewCartHandler:251）

涉及 7 个服务：frontend、currency、cart、redis-cart、recommendation、productcatalog、shipping（没有 ad）。

```mermaid
graph LR
  frontend -->|"min(5,9-k)+k"| productcatalog
  frontend -->|"2+k"| currency
  frontend -->|1| cart
  cart -->|1| redis-cart
  frontend -->|1| recommendation
  recommendation -->|1| productcatalog
  frontend -->|1| shipping
```

k=0（空购物车）时：fe→productcatalog 5，fe→currency 2。k=1 时：5+1=6，3。

**实验约定：单独运行 ViewCart 时 k=0**（新会话的购物车为空），因此每次请求的边权取 fe→productcatalog 5、fe→currency 2。

### 2.3 Checkout：GET /product → POST /cart → POST /cart/checkout

和内置 locustfile 一致：checkout() 先调用 addToCart()（locustfile.py:58-59），而 addToCart 本身包含 GET /product 和 POST /cart。下表把三次 HTTP 请求的边权相加（假设下单前购物车有 k 个条目）。

| 边 | GET /product | POST /cart | POST /cart/checkout | 合计 |
|---|---|---|---|---|
| fe→productcatalog | 6 | 1 | 5 | 12 |
| fe→currency | 2 | 0 | 1 | 3 |
| fe→cart | 1 | 1 | 0 | 2 |
| fe→recommendation | 1 | 0 | 1 | 2 |
| fe→ad | 1 | 0 | 0 | 1 |
| fe→checkout | 0 | 0 | 1 | 1 |
| recommendation→productcatalog | 1 | 0 | 1 | 2 |
| cart→redis-cart | 1 | 2 | 2 | 5 |
| checkout→cart | 0 | 0 | 2 | 2 |
| checkout→productcatalog | 0 | 0 | k | k |
| checkout→currency | 0 | 0 | k+1 | k+1 |
| checkout→shipping | 0 | 0 | 2 | 2 |
| checkout→payment | 0 | 0 | 1 | 1 |
| checkout→email | 0 | 0 | 1 | 1 |

涉及全部 11 个服务。

```mermaid
graph LR
  frontend -->|12| productcatalog
  frontend -->|3| currency
  frontend -->|2| cart
  frontend -->|2| recommendation
  frontend -->|1| ad
  frontend -->|1| checkout
  recommendation -->|2| productcatalog
  cart -->|5| redis-cart
  checkout -->|2| cart
  checkout -->|k| productcatalog
  checkout -->|"k+1"| currency
  checkout -->|2| shipping
  checkout -->|1| payment
  checkout -->|1| email
```

注意：fe→shipping 在 Checkout 路径里是 0（下单页不调用 GetQuote，运费由 checkout 计算）。

**实验约定：单独运行 Checkout 时 k=1**（每轮只加购 1 个商品，下单后 EmptyCart 会清空购物车），因此 checkout→productcatalog 为 1，checkout→currency 为 2。

### 2.4 与论文的对比

| 行为 | 论文中的服务数 | 源码统计 | 差异说明 |
|---|---|---|---|
| BrowseProduct | 6 | 7（含 redis-cart） | 去掉 redis-cart 后为 6：frontend、productcatalog、currency、cart、recommendation、ad |
| ViewCart | 6 | 7（含 redis-cart） | 去掉 redis-cart 后为 6：frontend、productcatalog、currency、cart、recommendation、shipping（集合与 BrowseProduct 不同：有 shipping，没有 ad） |
| Checkout | 11 | 11（含 redis-cart，不含 loadgenerator） | 数量相同，但口径不同：论文的 11 = 10 个业务服务 + loadgenerator，不含 redis-cart |

差异解释：论文采用 microservices-demo README 的服务口径（README.md:27-37 的服务表共 11 项，含 loadgenerator，不含 redis-cart）。本文档把 redis-cart 当作独立顶点，因为它是单独的 Deployment，cart→redis-cart 是真实的跨 Pod 网络调用，也参与放置。论文的 6/6/11 已由用户对照论文 PDF 核对。

## 3. 整体 SCG 与顶点权重

整体图只包含上面三种行为的边的并集，不做加权。内置 locustfile 里另外两个任务没有计入：index（GET /，homeHandler:59）还没做逐边分析；setCurrency（POST /setCurrency，handlers.go:499-523）没有调用任何下游 RPC，只设置 cookie。边上的标签是 Checkout 序列（2.3 节）的合计值。

```mermaid
graph LR
  locust --> frontend
  frontend -->|12| productcatalog
  frontend -->|3| currency
  frontend -->|2| cart
  frontend -->|2| recommendation
  frontend -->|1| ad
  frontend -->|"1 (仅 ViewCart)"| shipping
  frontend -->|1| checkout
  recommendation -->|2| productcatalog
  cart -->|5| redis-cart
  checkout -->|2| cart
  checkout -->|k| productcatalog
  checkout -->|"k+1"| currency
  checkout -->|2| shipping
  checkout -->|1| payment
  checkout -->|1| email
```

顶点权重 = 阶段 0 从 Deployment 读到的 CPU requests：

| 服务 | CPU requests |
|---|---|
| adservice | 200m |
| cartservice | 200m |
| checkoutservice | 100m |
| currencyservice | 100m |
| emailservice | 100m |
| frontend | 100m |
| paymentservice | 100m |
| productcatalogservice | 100m |
| recommendationservice | 100m |
| shippingservice | 100m |
| redis-cart | 70m |
| 合计（11 个服务） | 1270m |
| locust（计划复用 loadgenerator 镜像，按其 requests 计） | 300m |

节点 allocatable 是整台宿主机共享的 32 核，任何分组的 CPU 都放得下。

## 4. 分组（用户已于阶段 1 确认）

约束：locust 和 frontend 放在同一个节点；colocate 组让 BrowseProduct 子图全部落在一个节点；spread 组让调用边尽量跨节点。

### 4.0 default（基线）

按 notes/placement-default.txt 固定默认调度结果，作为对照基线（阶段 2 写成 placements/default.yaml）：

| 节点 | 服务 |
|---|---|
| w1 | adservice、emailservice |
| w2 | frontend、productcatalogservice、currencyservice、checkoutservice、redis-cart，以及 locust（按约束跟随 frontend） |
| w3 | cartservice、paymentservice、recommendationservice、shippingservice |

### 4.1 colocate（已选方案 B）

| 节点 | 服务 | CPU |
|---|---|---|
| w1 | 8 个服务 + locust：frontend、productcatalog、currency、cart、redis-cart、recommendation、ad、shipping，外加 locust | 1270m = 8 个服务 970m + locust 300m |
| w2 | checkout、payment、email | 300m |
| w3 | 空 | 0 |

注意：w1 的 1270m 包含 locust 的 300m。它和第 3 节"11 个服务合计 1270m"数值相同，只是巧合，两者统计的对象不同。

理由：BrowseProduct 的 7 个服务和 13 次调用全部在 w1 上；shipping 也放在 w1，所以 ViewCart 同样完全不跨节点。

跨节点调用次数（每次请求）：

| 行为 | 方案 B（已选） | 方案 A（未选，shipping 在 w2，留作对照） |
|---|---|---|
| BrowseProduct | 0 / 13 | 0 / 13 |
| ViewCart（k=0） | 0 | 1（fe→shipping） |
| Checkout 序列 | fe→checkout 1 + checkout→cart 2 + checkout→productcatalog k + checkout→currency k+1 + checkout→shipping 2 = 2k+6；k=1 时为 8 | 2k+4；k=1 时为 6 |

选择 B 的代价：Checkout 每次多 2 次跨节点调用（checkout→shipping 的 GetQuote 和 ShipOrder）。

### 4.2 spread

| 节点 | 服务 | CPU |
|---|---|---|
| w1 | frontend、locust | 400m |
| w2 | checkout、redis-cart、recommendation | 270m |
| w3 | cart、productcatalog、currency、shipping、payment、email、ad | 900m |

逐条核对（共 16 条边）：
- locust→frontend：同节点（约束要求）。
- frontend 的 7 条出边：frontend 在 w1，所有下游都在 w2/w3，全部跨节点。
- recommendation(w2)→productcatalog(w3)：跨节点。
- cart(w3)→redis-cart(w2)：跨节点。
- checkout(w2)→cart、productcatalog、currency、shipping、payment、email（都在 w3）：6 条全部跨节点。

结果：除 locust→frontend 外，15 条业务边全部跨节点。三种行为的每次调用都要跨节点。

### 4.3 局限
- 边权是静态 RPC 次数，没有考虑消息大小和处理时间。
- 服务计数口径和论文不同（本文档含 redis-cart，论文含 loadgenerator），见 2.4。
- index 行为没有计入。
- pymetis 划分对比留到分组确认之后再做。
