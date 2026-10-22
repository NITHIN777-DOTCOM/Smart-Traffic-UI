# Engine source

A byte-for-byte copy of the files the live pipeline needs from Santhosh's PPO repo.
Written by `bridge/scripts/sync_engine.py`; do not edit files in `engine/` by hand.
The bridge checks every file below against its SHA-256 before it runs.

- Source repo: `C:\Users\Juju\Desktop\Smart-Traffic-PPO`
- App folder: `smart_traffic_ppo`
- Branch: `refined/aligned-reward-handover`
- Commit: `dfd7c5ec02a8eb94858c7c1cd9c858b863feedad`
- Commit date: 2026-10-18 20:05:19 +0530
- Commit subject: Add the paper, updated with every scenario and the ground-truth check
- Copied: 2026-10-22T23:05:26+05:30
- Files: 48, 12,624,546 bytes
- Not copied: legacy/, logs/, results/, research/, sumo_files/, data/, notebooks, docs, training-only code, every other checkpoint. Lazy imports never reached by the replay (CMNN inference: use_cmnn is off; intersection_runner.crop_road_frame: no road has crop_roi) are not copied either.

| File | Bytes | SHA-256 |
|---|---:|---|
| `models/ppo_rush_hour_mlp_aligned_rand_101_final.pth` | 444986 | `0a1d71f2335e256ae1f81cc68793f5d41178f07e95fd13a27d664270603d4306` |
| `models/yolo26n.pt` | 5581179 | `db3c501a46bcc47cde4a891b2f1f8e44c2cf89a8e8ea31520e66946907cdd210` |
| `lane_weight.pt` | 6254051 | `4c566640355b3176459b8bd68b8592eeefede98a8b62d3c8967b64bf92ffa496` |
| `configs/camera_yolo26.yaml` | 960 | `9e842e9cc7cb0b000d7fa2f7217e6df68dc13330903a945d40003584c79dcc42` |
| `configs/deployed_models.json` | 4306 | `d274bd74f567c77a05088867a3739639f28086d670dcd4072d485f6a4903953b` |
| `src/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/baselines/__init__.py` | 641 | `6efeedf649d8556c459d64542af567d9fff44a16e47f255e42108d948f6aa512` |
| `src/baselines/adaptive_simple.py` | 2011 | `406e007da2e5cf337dc71955ac31c2710f604784f158aa5b89f13c3a35ac2161` |
| `src/baselines/base.py` | 562 | `cb7c5d40c612adac255ad9d06b232659144d7b2861851f7346a04abd2a4375f4` |
| `src/baselines/demand.py` | 2697 | `ef9057a274f1f0324182b41a86980b13004e521ae7e4c34fe15a36921c0bae30` |
| `src/baselines/fixed_time.py` | 1586 | `a39bf1fe0e9f51e240a45da10e89da10cac272ad055338ec44427dd4ba360f27` |
| `src/baselines/fully_actuated.py` | 1055 | `e6c839c9bc04f2ef2a252f3b9fcffc088e11e29b2da7fe386c2c9e747eea73f8` |
| `src/baselines/longest_queue.py` | 488 | `ff57b5a1842cbe6e42aacd27a1dc3a34ecf2c14e23f44849f1d80c5a375144ef` |
| `src/baselines/pressure_proxy.py` | 871 | `49cb402794102c56d203028dab0c41edbaec071d53b514419c0f01f8b818dd24` |
| `src/baselines/random_controller.py` | 551 | `ffe148e07e7befddd6e2dcf67e2410025ea2d6a0dc0b9d04ea32511dac6a79c2` |
| `src/cmnn/__init__.py` | 873 | `53ecdb6efb06f6d5f9b11f54344e734850f8499b0e9798afec16458d5c85a8fe` |
| `src/cmnn/features.py` | 10056 | `330c623a3e4c1ddd65bba445acc4135018d0836169a86f7fd37cac7e07637796` |
| `src/deployment/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/deployment/signal_program.py` | 8188 | `a27dacc572700a016d720e57d3b397e0573c5a16614cec74d5fbf7d458fd9ab6` |
| `src/deployment/video_replay.py` | 19399 | `489f3e0e356abbf5ec9ccf8dacf883c155063d9a5bfec85965d184f199faa6e4` |
| `src/perception/__init__.py` | 379 | `491885528a8d7e8ab74c3e1e4c732d2fb53d6cc9129eaf4af06c2133bc8f2245` |
| `src/perception/camera_bridge.py` | 42043 | `696b2f139095cbcf132c22b73ec71f75eb81277544f73f455653ce7362c813a7` |
| `src/perception/kinematics.py` | 15892 | `1cd8f9fc5516c36a2c044e104f5470df6db0a2f304f35f53ad34821db4a17d7c` |
| `src/perception/lane_detector.py` | 15947 | `f8fa912f631c9c2b7705b642ffe52d98c139308ba558e80cb75abc818279d480` |
| `src/perception/lane_direction.py` | 7860 | `b26c8360c7ddf43ea53dc81355689f8fed59fd567952be7ed14214635dc2dd4f` |
| `src/perception/state_extractor.py` | 22467 | `e018fbdeb2788a81f295a7ddfb6b734678a2e6a774135a3e0ed8cce005c26870` |
| `src/perception/tracker.py` | 24261 | `1fd664a697b9bb375539daf8857a20464efe005a31359e1b08d27416a8083e04` |
| `src/perception/vehicle_classes.py` | 8476 | `c5e2f0f3884849ecd30b2ae2b8ffcaf7b7f1a97396d2f29b0edc3ea0736a649c` |
| `src/perception/vehicle_table.py` | 2724 | `653b346c2744e9d2b287f8ff02e47c534fc3617b5be4b1885329536276169c12` |
| `src/ppo/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/ppo/agent.py` | 24476 | `dd93a6fb78d5d739b2365d70f2a66b59e594dcbf5c779f167ec43d3ae07c9b6c` |
| `src/ppo/checkpoint.py` | 3551 | `e868a18bf00aeaded3736edf858a8328f73eca7b7f87163173930ef90a018130` |
| `src/ppo/history.py` | 4040 | `29425fd3e88918433d067c691f550c3faf1b4502ce69e43c4f275e2d0af713bf` |
| `src/ppo/memory.py` | 1198 | `9da75929393f4df136a941f99f1b11239595ac0dbe56ef8a34ab362db875b3ce` |
| `src/ppo/networks.py` | 6642 | `b6d31c89f59a3cd414c5d7391c51008a49e1574a5e0ffe25dd09370ffd768751` |
| `src/ppo/normalization.py` | 8918 | `73581385ff4768a52379c0ea83773a626c53e751464ad5b0d3e51f9e566529b8` |
| `src/safety/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/safety/edge_case_governor.py` | 28107 | `d25dab594a38a6d17e676b0a37e3f9320a997b397d416128ab1f24476e72e3d3` |
| `src/state/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/state/historical.py` | 7597 | `1803dd305685b13159f1415b3172fe9b694251fef0be504ff3e1d5bee5142e55` |
| `src/state/phase_topology.py` | 3870 | `c52272e1e75d25bf5bb10b8d226c36f0ba7f7c44b08d0621568b3d81959606e8` |
| `src/state/temporal.py` | 4261 | `183a7c5d3fb0089adfcb5d0a1ab6953d5d2b91a74c68f08d3bfec444a774bbcc` |
| `src/state/traffic_state.py` | 25576 | `b01e55264c215ec104ea53fcb5d12ed9d52ad1313f49bbe3dc1d31cef3912723` |
| `src/state/weather.py` | 8864 | `3137c2b12e692e69f4fc408602ec5ab30eaeab02214bc0fb92a2c383246af9b7` |
| `src/sumo_env/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/sumo_env/sumo_generator.py` | 15627 | `b1a919ea3620a64e3c0eb67f098e4f0bba5f5cbeb7a35678ee79f7b86b12697a` |
| `src/utils/__init__.py` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/utils/paths.py` | 7310 | `4afe85e552c56f4bdc168b3ee4e587177d0ecd4eb07e2225e4a06752bc5eb0c7` |
