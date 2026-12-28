import json

from app.api.router import modules
from app.core.config import Settings
from app.services.collection_outcomes import latest_outcomes, record_outcome
from app.services.system_configuration import SystemConfiguration


def test_retired_monitor_not_in_catalogue_or_active_schedules(tmp_path):
    settings = Settings(_env_file=None, log_dir=tmp_path)
    config = SystemConfiguration(settings)
    value = config.default()
    value['schedules']['social'] = {'enabled': True}
    value['schedules']['social_cubes'] = {'enabled': True}
    config._persist(value, config.cipher())
    loaded = config.load()
    assert not ({'social', 'social_cubes'} & loaded['schedules'].keys())
    assert 'social-monitor' not in {item['id'] for item in modules()['modules']}
    assert 'institution-ownership' in {item['id'] for item in modules()['modules']}
    assert not record_outcome(
        settings, 'social-weibo', run_key='new', outcome='success', trigger='manual'
    )
    assert 'social-weibo' not in latest_outcomes(settings)['items']
    # Historical configuration remains on disk, unchanged by a read.
    row = config.record()
    state = json.loads(config.cipher().decrypt(row[1]))
    assert state['schedules']['social']['enabled']
    assert not (tmp_path / 'social').exists()
