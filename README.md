<img src="docs/icon.svg" width="96" align="right" alt="">

# k8s-spiderweb

[![test](https://github.com/danielboboc00/k8s-spiderweb/actions/workflows/test.yaml/badge.svg)](https://github.com/danielboboc00/k8s-spiderweb/actions/workflows/test.yaml)

One Helm install that gives a Kubernetes cluster metrics, logs and alerts, already connected to each other.

```sh
helm install spiderweb oci://ghcr.io/danielboboc00/k8s-spiderweb -n monitoring --create-namespace
```

Or [with Argo CD](#with-argo-cd).

**Every change is tested on four new, empty clusters**: installed, used, upgraded and removed. An app crashes
there on purpose, and the test passes only when the email about it arrives and its button opens the logs of
the crash. [Everything that is tested](#tested-from-end-to-end)

It has also been run by hand on AKS and on bare metal.

![The home page: numbers on top, then the cluster drawn as a web, with one broken app in red](docs/home.png)

The parts are the usual ones: Prometheus, Grafana, Loki, Alloy and Alertmanager. Each has a good chart
of its own. What takes the time is making them work together, and this chart is that work, done once:

- **One page shows what is wrong.** The cluster is drawn as a web: its namespaces, their apps, and the
  websites the apps answer for. An app with missing pods is red, and so is its thread to the middle.
  Click it to open its page.
- **An app has the same name everywhere.** Its processor, memory, restarts and logs are on one page,
  because log lines are stored under the name of the Deployment, not of a pod that is gone tomorrow.
- **The alert email opens the logs of that moment.** Pods that crash, apps with missing pods, failed jobs,
  disks that fill up, nodes that are gone: the alerts are ready, and the button in the email leads to the page
  of the app, at the minutes around the problem.
- **Errors in the logs are counted**, for every app, without changing the apps.
- **One email a week** tells how the week went, also when nothing happened.
- **What you add later is picked up**: every ServiceMonitor, PodMonitor, Probe and PrometheusRule, in any
  namespace, with no special label.

<table>
<tr><th>An alert, and the page its button opens</th><th>The email of the week (an example)</th></tr>
<tr>
<td width="50%" valign="top">
<img src="docs/alert.png" alt="The alert email: what is wrong, since when, and a button to the logs of that moment">
<img src="docs/app.png" alt="The page of the app: no pod is ready, four restarts, and in the logs the reason of the crash">
</td>
<td width="50%" valign="top">
<img src="docs/week.png" alt="The weekly email: alerts, nodes, apps, errors in the logs, volumes">
</td>
</tr>
</table>

## Tested from end to end

The clusters, new for every change:

| Cluster | Nodes | Kubernetes | Installed with | Container runtime |
|---|---|---|---|---|
| kind | 3 | 1.37 | Helm 4 | containerd |
| kind | 1 | 1.34 | Helm 3 | containerd |
| kind | 1 | 1.37 | Argo CD 3.6 | containerd |
| minikube | 1 | 1.37 | Helm 4 | Docker |

Six small apps run on each, and one of them keeps crashing. [The test](test) follows every thread to its end,
and passes only when all of this is true:

| What | What has to be true |
|---|---|
| **Install** | It works as it comes, and the emails can be switched on later. |
| **Metrics** | Prometheus reaches everything it is meant to read, on every node, and all its rules, more than 200, can be evaluated. |
| **Logs** | What each app writes is found in Grafana under the name of the app. Lines come from every node, and they keep coming. |
| **Pages** | Every panel has something to show. |
| **The web** | The websites and their apps are connected, and only the crashing app is red, with its thread to the middle. |
| **Alert** | The crash becomes an email, through a mail server that wants TLS and a password, and its button opens the logs of the crash. |
| **False alarms** | There are none. Only the forecasts of a full disk are left out, because they need hours of data. |
| **Weekly email** | It arrives and names the app that is down. |
| **Heartbeat** | It reaches its address, again and again. |
| **Settings** | The cluster accepts the examples on this page, and a wrong setting is refused with the reason. |
| **Second install** | Helm refuses it, because there is a Prometheus already. |
| **Upgrade** | With the same settings, the password stays and no pod restarts. |
| **Uninstall** | The volumes with the metrics and the logs, two Secrets, one Service and the definitions of the operator stay. The commands [at the end of this page](#update-and-remove) remove all but the definitions. |
| **Argo CD** | The [application on this page](#with-argo-cd) updates the last release to the new version and stays in sync. No pod is replaced when everything is rendered again. |

A run takes about ten minutes. To save time, the alert about the crash does not wait its usual 15 minutes. The
pictures of Grafana and of the alert on this page are from one of these clusters.

To run the same test on a cluster of your own that can be thrown away (`test/argocd.sh` is the one with Argo CD):

```sh
helm dependency build chart && test/run.sh
```

**Run by hand:** AKS and bare metal.

**Not tried yet:** EKS, GKE and Flux. EKS and GKE should work the same, but a new EKS cluster has no default
StorageClass, so [name one](#storage) at the first install.

## Is it for your cluster?

Yes, if it has no monitoring yet and you want to know tomorrow why something broke tonight.

No, if it already has a Prometheus: the install notices and stops. Also not if you need logs for months,
several copies of everything, or one place for many clusters. Then take the charts one by one. And not where
the nodes are hidden from you (GKE Autopilot, EKS Fargate).

It asks for a quarter of a processor and 1.1 GB of memory on the first node (a tenth of that on each
other node) and for three volumes: 20 GB for metrics, 20 GB for logs, 2 GB for Grafana. On the test clusters,
with their few small apps, all of it used 0.8 to 1.5 GB of memory.

## Open it

```sh
kubectl -n monitoring get secret spiderweb-grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo
kubectl -n monitoring port-forward svc/spiderweb-grafana 3000:80
```

Then http://localhost:3000, user `admin`.

## Get the emails

Write a `values.yaml`:

```yaml
clusterName: prod
timeZone: Europe/Berlin
email:
  to: you@example.com
  from: alerts@example.com
  server: smtp.example.com:587
  username: alerts@example.com
```

Give it the password, then apply it:

```sh
kubectl -n monitoring create secret generic spiderweb --from-literal=smtp-password='...'
helm upgrade spiderweb oci://ghcr.io/danielboboc00/k8s-spiderweb -n monitoring -f values.yaml
```

Do not wait for Monday to see if it works:

```sh
kubectl -n monitoring create job --from=cronjob/spiderweb-weekly-report report-now
```

## Settings

| Setting | Default | |
|---|---|---|
| `clusterName` | | shown in the subject of every email |
| `grafanaUrl` | `http://localhost:3000` | where the buttons in the emails point |
| `timeZone` | `Etc/UTC` | for the times in the emails and for the weekly report |
| `email` | off | `to`, `from`, `server`, `username`; `tls` and `verifyTls` for a mail server without a proper certificate |
| `weeklyReport.schedule` | `0 8 * * 1` | Mondays at 08:00 |
| `heartbeat` | `false` | calls an address of yours every few minutes, so that a service outside can tell you when the whole cluster is gone. The address goes into the Secret `spiderweb` too, as `heartbeat-url` |

Everything else belongs to the charts inside and can be set under their names: `kube-prometheus-stack`,
`loki` and `alloy`. [values.yaml](chart/values.yaml) shows what is set already.

### Storage

The volumes come from the default StorageClass. Loki stops taking new lines when the disk under its volume is
90% full (on a laptop, that is the disk of the laptop), and an alert tells you.

To choose another class or other sizes, do it at the first install. Kubernetes does not change these volumes
later.

```yaml
kube-prometheus-stack:
  prometheus:
    prometheusSpec:
      retention: 30d
      retentionSize: 45GB # below the size of the volume
      storageSpec:
        volumeClaimTemplate:
          spec:
            storageClassName: fast
            resources:
              requests:
                storage: 50Gi
  grafana:
    persistence:
      storageClassName: fast
loki:
  loki:
    limits_config:
      retention_period: 720h # 30 days
  singleBinary:
    persistence:
      storageClass: fast
      size: 50Gi
```

### Grafana on your own address

```yaml
grafanaUrl: https://grafana.example.com
kube-prometheus-stack:
  grafana:
    grafana.ini:
      server:
        root_url: https://grafana.example.com
    ingress:
      enabled: true
      ingressClassName: traefik
      hosts: [grafana.example.com]
      tls:
        - hosts: [grafana.example.com]
          secretName: grafana-tls
```

### Clusters that restrict pods

Two parts have to look at the node itself: Alloy reads the log files, node-exporter the processor, memory
and disks. Where Pod Security refuses that, allow it for this namespace:

```sh
kubectl label namespace monitoring pod-security.kubernetes.io/enforce=privileged
```

## With Argo CD

Argo CD renders the chart again and again, and Grafana would get a new password every time. So choose it yourself:

```sh
kubectl create namespace monitoring
kubectl -n monitoring create secret generic spiderweb --from-literal=admin-user=admin --from-literal=admin-password='...'
```

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: spiderweb
  namespace: argocd
spec:
  project: default
  source:
    repoURL: ghcr.io/danielboboc00
    chart: k8s-spiderweb
    targetRevision: 0.1.1
    helm:
      valuesObject:
        kube-prometheus-stack:
          crds:
            upgradeJob:
              enabled: false # Argo CD updates them
          grafana:
            admin:
              existingSecret: spiderweb
  destination:
    server: https://kubernetes.default.svc
    namespace: monitoring
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
      - ServerSideApply=true
```

The [settings](#settings) go under `valuesObject`, and the mail password into the same Secret, as `smtp-password`.

Unlike `helm install`, Argo CD does not notice a Prometheus that is there already. Deleting the application leaves
the same things behind as `helm uninstall`.

## Update and remove

```sh
helm upgrade spiderweb oci://ghcr.io/danielboboc00/k8s-spiderweb -n monitoring --reset-then-reuse-values
helm uninstall spiderweb -n monitoring
```

An uninstall leaves the metrics and the logs for another install. To delete them too, if nothing else lives in
the namespace:

```sh
kubectl delete namespace monitoring
kubectl -n kube-system delete service spiderweb-kubelet
```

The definitions of the Prometheus operator (`kubectl get crd | grep monitoring.coreos.com`) stay too, because
deleting them deletes every ServiceMonitor and PrometheusRule in the cluster.

## License

MIT. The charts and programs it installs have licenses of their own.
