# Flask + MongoDB on Kubernetes (Minikube)

A Flask app (`/` and `/data`) backed by an authenticated MongoDB StatefulSet with persistent storage, autoscaling and resource limits.

## Architecture

```
 your Mac --NodePort 30007--> flask-service --> flask-app pods (2-5, HPA)
                                                      |
                                       mongodb-service (headless, internal)
                                                      |
                                            mongodb-0 (StatefulSet) --> PVC --> PV
```

## Project layout

```
app.py, requirements.txt, Dockerfile
k8s/ secret.yaml, mongo-pv-pvc.yaml, mongo-statefulset.yaml,
     mongo-service.yaml, flask-deployment.yaml, flask-service.yaml, flask-hpa.yaml
screenshots/ hpa-scale-up.png
```

## Prerequisites
Docker Desktop (running), Minikube, kubectl, a Docker Hub account.

## 1. Build and push the image
```bash
docker login
docker build -t shri2310/flask-mongo-app:v1 .
docker push shri2310/flask-mongo-app:v1
```
Built on an Apple Silicon Mac, so the image is arm64, which matches the Minikube node on the same machine.

## 2. Start the cluster
```bash
minikube start --driver=docker
minikube addons enable metrics-server
```

## 3. Deploy
```bash
kubectl apply -f k8s/
kubectl get pods,svc,pvc,pv,hpa
```
Wait until `flask-app-*` (x2) and `mongodb-0` are `Running`.

## 4. Access the app
```bash
minikube service flask-service --url
```
Keep this terminal open (required for the Docker driver on macOS) and use the printed URL:
```bash
curl http://127.0.0.1:PORT/
curl -X POST -H "Content-Type: application/json" -d '{"sampleKey":"sampleValue"}' http://127.0.0.1:PORT/data
curl http://127.0.0.1:PORT/data
```

## Part 1 cookie point: why use a virtual environment?
A virtual environment gives each Python project its own isolated set of packages. This avoids version conflicts between projects, keeps the system Python clean, and makes the setup reproducible, because `requirements.txt` lists exactly what to install on any machine.

## DNS resolution inside the cluster
Every Service gets a DNS name from the cluster DNS server (CoreDNS), in the form
`<service>.<namespace>.svc.cluster.local`. Each pod's `/etc/resolv.conf` points to CoreDNS and lists the search domains, so within the same namespace the short name `mongodb-service` is enough.

When Flask connects to `mongodb-service:27017`:
1. The pod asks CoreDNS to resolve `mongodb-service`.
2. The search domain expands it to `mongodb-service.default.svc.cluster.local`.
3. Because the Service is headless (`clusterIP: None`), CoreDNS returns the IP of the MongoDB pod directly. A StatefulSet pod also gets a stable name: `mongodb-0.mongodb-service.default.svc.cluster.local`.
4. Flask connects to that IP.

Pod IPs change when pods restart, but the DNS name stays the same, so we never hard-code IPs. The Flask Deployment sets `MONGODB_HOST=mongodb-service`, and the credentials come from the `mongo-secret` Secret.

## Resource requests and limits
- **Request**: the amount of CPU/memory the scheduler *reserves* for the container. A pod is placed only on a node that has this much free. It is also the baseline the HPA uses to compute CPU utilization.
- **Limit**: the maximum the container may use. Exceeding the CPU limit causes throttling; exceeding the memory limit causes the container to be OOMKilled.

Both Flask and MongoDB use: request `200m` CPU / `250M` memory, limit `500m` CPU / `500M` memory. This prevents one pod from starving others and makes behavior predictable.

## Design choices
| Choice | Why | Alternative considered |
|---|---|---|
| MongoDB as StatefulSet | Stable identity and storage for a database | Deployment: pod identity/storage not stable |
| Headless Service for Mongo | Internal only, direct DNS to pod, standard for StatefulSets | Normal ClusterIP also works; both are internal |
| NodePort for Flask | Simple access from the local machine on Minikube | LoadBalancer (needs `minikube tunnel`), Ingress (extra setup) |
| hostPath PV + PVC (`storageClassName: manual`) | Meets the PV/PVC requirement on a single-node local cluster | Dynamic provisioning via `volumeClaimTemplates` (better for multi-replica or production) |
| Secret for credentials | Keeps passwords out of the image and Deployment YAML | ConfigMap (not meant for secrets); external secret managers in production |
| `mongo:6.0` | Compatible with the pinned `pymongo==3.12.0`; the latest Mongo is newer than that driver supports | Upgrade pymongo to 4.x and use `mongo:latest` |
| Single Mongo replica | Enough for the assignment | Replica set for high availability |
| Flask dev server | Matches the given app | gunicorn for production |

## Testing

### Database interaction
```bash
curl -X POST -H "Content-Type: application/json" -d '{"sampleKey":"sampleValue"}' http://127.0.0.1:49461/data
# {"status":"Data inserted"}
curl http://127.0.0.1:49461/data
# [{"sampleKey":"sampleValue"}]
```

### Persistence
Deleted the MongoDB pod with `kubectl delete pod mongodb-0`. The StatefulSet recreated it and it was `1/1 Running` again after about 11 seconds. `GET /data` still returned `[{"sampleKey":"sampleValue"}]`, so data survives pod restarts through the PV/PVC.

### Authentication
```bash
kubectl exec -it mongodb-0 -- mongosh --eval "db.getSiblingDB('flask_db').data.find()"
# MongoServerError: command find requires authentication
```
Unauthenticated access is rejected, while Flask connects successfully with the credentials from the Secret.

### Autoscaling
Load was generated from a `load-gen` Deployment of Python pods sending repeated requests to `/data` through the Service DNS name. Before the load, CPU was about 1% with 2 replicas. With load, CPU rose to 50-64%.

On a 2-CPU Minikube node, the load pods and Flask pods compete for CPU, so average Flask CPU stayed under the 70% target. To demonstrate scaling, I temporarily lowered the HPA threshold to 30%. The HPA scaled the Deployment from 2 to 4 and then to 5 replicas (the maximum) with CPU at 108%. After the test I removed the load and re-applied `k8s/flask-hpa.yaml` to restore the 70% threshold.

```
NAME        REFERENCE              TARGETS         MINPODS   MAXPODS   REPLICAS
flask-hpa   Deployment/flask-app   cpu: 108%/30%   2         5         5
```

![HPA scale-up](screenshots/hpa-scale-up.png)

### Issues encountered
- **Docker daemon not running:** `minikube start` failed with `Cannot connect to the Docker daemon`. Fixed by opening Docker Desktop and waiting for the engine to start.
- **DNS lookup failure in a load pod:** `wget: bad address 'flask-service:5000'`. Using the fully qualified name `flask-service.default.svc.cluster.local` resolved it.
- **`kubectl run -it` load pods ended in `Error`:** switched to a background Deployment for the load generator.
- **`wget` loops used too much CPU on the node:** switched to a lighter Python load generator, and used the temporary 30% threshold described above.

## Troubleshooting
- Pod not starting: `kubectl describe pod <name>` and `kubectl logs <name>`
- HPA shows `<unknown>` CPU: wait about a minute and check `minikube addons enable metrics-server`
- Mongo credentials only apply on first initialization of an empty data directory. If you change the password later, delete the data: `minikube ssh -- sudo rm -rf /data/mongodb` and recreate the pod.
