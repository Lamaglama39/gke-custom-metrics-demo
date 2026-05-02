# Custom Metrics Autoscaling Demo

GKE の `AutoscalingMetric` CRD を使い、カスタムメトリクスでスケーリングの動作検証をするデモ。

* [Expose custom metrics for autoscaling](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/expose-custom-metrics-autoscaling)

## アーキテクチャ

```mermaid
graph TD
    CLIENT["クライアント（curl）"]
    PF["kubectl port-forward<br>svc/queue-app 8080:8080"]

    subgraph GKE["GKE クラスター"]
        SVC["Service: queue-app<br>ClusterIP"]

        subgraph POD["queue-app Pod（1〜5台）"]
            APP["POST /enqueue → queue_depth +1<br>POST /dequeue → queue_depth -1<br>GET  /metrics → app_queue_depth"]
        end

        AM["AutoscalingMetric<br>queue-depth-metric<br>port: 8080 / path: /metrics<br>app_queue_depth → queue-depth"]
        FW["GKE内部コンポーネント<br>(メトリクス収集・スクレイプ)"]
        EXTAPI["autoscaling API"]
        HPA["HPA: queue-app-hpa<br>averageValue: 5<br>min: 1 / max: 5"]
        DEPLOY["Deployment: queue-app"]
    end

    CLIENT -->|"POST /enqueue・/dequeue"| PF
    PF --> SVC
    SVC --> APP
    FW -->|スクレイプ設定を参照| AM
    FW -->|"GET /metrics（Pod IPに直接スクレイプ）"| APP
    FW -->|メトリクス値を登録| EXTAPI
    EXTAPI -->|メトリクス値を提供| HPA
    HPA -->|レプリカ数を調整| DEPLOY
    DEPLOY -.->|Podを管理| POD
```

## インフラのセットアップ

### Step 1. 環境変数の設定

以降のコマンドで共通して使用する変数を設定する。

```bash
export PROJECT_ID=$(gcloud config get project)
export REGION="asia-northeast1"
export CLUSTER_NAME="custom-metrics-cluster"
export REPO_NAME="custom-metrics-repo"
```

### Step 2. GKE クラスターの作成

AutoscalingMetric を使う場合 GKE **1.35.1-gke.1396000 以上**が必須。
Rapid チャンネルを指定することで条件を満たすバージョンが自動的に選択する。

検証用途のためコストを最小化する構成で作成する。

```bash
gcloud container clusters create ${CLUSTER_NAME} \
    --project=${PROJECT_ID} \
    --location=${REGION}-a \
    --release-channel=rapid \
    --machine-type=e2-medium \
    --num-nodes=2 \
    --spot
```

作成後、kubectl の認証情報を取得する。

```bash
gcloud container clusters get-credentials ${CLUSTER_NAME} \
    --location=${REGION}-a \
    --project=${PROJECT_ID}
```

### Step 3. Artifact Registry リポジトリの作成

```bash
gcloud artifacts repositories create ${REPO_NAME} \
    --project=${PROJECT_ID} \
    --repository-format=docker \
    --location=${REGION}
```

---

## セットアップ

### Step 1. イメージのビルドとプッシュ

Cloud Build を使ってビルド・プッシュする。

```bash
export IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/queue-app:latest"

gcloud builds submit \
    --project=${PROJECT_ID} \
    --region=${REGION} \
    --tag=${IMAGE} \
    app/
```

### Step 2. `deployment.yaml` のイメージ URL を書き換える

```bash
# Linux
sed -i "s|REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/queue-app:latest|${IMAGE}|g" \
  manifests/deployment.yaml
```

```bash
# Mac
sed -i '' "s|REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/queue-app:latest|${IMAGE}|g" \
  manifests/deployment.yaml
```

### Step 3. Kubernetes リソースのデプロイ

```bash
# namespace → app → HPA の順に適用
kubectl apply -f manifests/namespace.yaml
kubectl apply -f manifests/deployment.yaml
kubectl apply -f manifests/service.yaml
kubectl apply -f manifests/autoscaling-metric.yaml
kubectl apply -f manifests/hpa.yaml
```

起動確認:

```bash
kubectl get pod -n custom-metrics-demo
kubectl get hpa -n custom-metrics-demo
kubectl describe autoscalingmetric queue-depth-metric -n custom-metrics-demo
```

---

## スケーリング検証

### Step 1. メトリクスの初期確認

HPA がメトリクスを取得できているか確認する。

```bash
kubectl describe hpa queue-app-hpa -n custom-metrics-demo
```

`Metrics` セクションに `queue-depth` が表示されれば正常。

### Step 2. queue_depth を上げてスケールアウトを確認

ローカルからポートフォワードで負荷をかける。

```bash
kubectl port-forward svc/queue-app 8080:8080 -n custom-metrics-demo
```

別ターミナルで `/enqueue` を繰り返し呼び出す（queue_depth を 10 以上にするとスケールアウトが発生）:

```bash
# 15回 enqueue する
for i in $(seq 1 15); do
  curl -s -X POST http://localhost:8080/enqueue
  echo ""
done

# 現在の値を確認
curl -s http://localhost:8080/metrics
```

HPA のスケール状況を監視:

```bash
kubectl get hpa queue-app-hpa -n custom-metrics-demo -w
```

`averageValue: 5` の設定で、1 Pod の queue_depth が 10 になると
`ceil(1 * 10 / 5) = 2` レプリカへスケールアウトする。

### Step 3. queue_depth を下げてスケールインを確認

```bash
# 全 queue を消化
for i in $(seq 1 15); do
  curl -s -X POST http://localhost:8080/dequeue
  echo ""
done
```

スケールインの安定化ウィンドウを **60秒** に設定しているため、queue_depth が下がってから約1分後にレプリカ数が減る。
（`manifests/hpa.yaml` の `behavior.scaleDown.stabilizationWindowSeconds` で変更可能。デフォルトは300秒。）

---

## リソース一覧

| リソース | 名前 | Namespace | 説明 |
|---------|------|-----------|------|
| Namespace | `custom-metrics-demo` | - | デモ専用 |
| Deployment | `queue-app` | custom-metrics-demo | メトリクスを公開するサンプルアプリ |
| Service | `queue-app` | custom-metrics-demo | ClusterIP |
| AutoscalingMetric | `queue-depth-metric` | custom-metrics-demo | `/metrics` から `app_queue_depth` を収集 |
| HPA | `queue-app-hpa` | custom-metrics-demo | averageValue > 5 でスケールアウト |

---

## クリーンアップ

### Kubernetes リソースの削除

```bash
kubectl delete -f manifests/hpa.yaml
kubectl delete -f manifests/autoscaling-metric.yaml
kubectl delete -f manifests/service.yaml
kubectl delete -f manifests/deployment.yaml
kubectl delete -f manifests/namespace.yaml
```

### GCP リソースの削除

```bash
# GKE クラスターの削除
gcloud container clusters delete ${CLUSTER_NAME} \
    --location=${REGION}-a \
    --project=${PROJECT_ID}

# Artifact Registry リポジトリの削除
gcloud artifacts repositories delete ${REPO_NAME} \
    --location=${REGION} \
    --project=${PROJECT_ID}
```
