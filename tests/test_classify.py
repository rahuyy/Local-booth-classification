"""Offline regression tests using an invented catalog and placeholder numbers."""
import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from classify import classify
from public_cover import public_cover


AVATARS = {'Orbit': '오빗', 'Petal': '페탈', 'Flint': '플린트', '飛鳥': '아스카'}
CATALOG = [
    {'id': 'dress', 'name': 'Azure Parka', 'cat': '2', 'tags': ['후드'],
     'desc': '테스트용 후드입니다.', 'aliases': ['푸른 파카'], 'codes': [90000001],
     'files': [{'name': 'Azure_Parka_v1.0_Orbit.zip', 'sub': 'Orbit'},
               {'name': 'AZP_Orbit_Plus_Gimmick_V1.0.0.zip', 'sub': 'Orbit'}]},
    {'id': 'face', 'name': 'Face Tracking', 'cat': '8', 'tags': ['페이셜'],
     'files': [{'name': 'FTsetting_Orbit.zip', 'sub': 'Orbit'}]},
    {'id': 'effect', 'name': 'Silver Echo', 'cat': '8', 'tags': ['기믹'], 'codes': [90000002],
     'files': [{'name': 'MoonSpark_Gimmick_Orbit_v1.0.zip'}]},
    {'id': 'hair', 'name': 'Blue Comet Hair', 'cat': '3', 'files': []},
]


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.catalog = deepcopy(CATALOG)

    def check(self, filename, members=(), **expected):
        original = deepcopy(self.catalog)
        result = classify(filename, list(members), self.catalog, AVATARS)
        self.assertEqual(self.catalog, original)
        self.assertNotIn('reason', result, filename)
        for field, value in expected.items():
            self.assertEqual(result[field], value, (filename, result))

    def pending(self, *filenames):
        for filename in filenames:
            with self.subTest(filename=filename):
                result = classify(filename, [], self.catalog, AVATARS)
                self.assertTrue(result.get('reason'), (filename, result))

    def test_existing_variants(self):
        self.check('Azure_Parka_2025-09-20_Petal_v1.2.zip', existing='dress', code=90000001, sub='Petal')
        self.check('푸른 파카_페탈.zip', existing='dress', sub='Petal')
        self.check('Azure_Parka_MaterialTexture.zip', existing='dress', sub='Common')
        self.check('Azure_Parka__Fullpack.zip', existing='dress', sub='Fullpack')
        self.check('Azure Parka Special__Orbit.zip', existing='', sub='Orbit')

    def test_code_and_alias_conflicts(self):
        self.check('BOOTH-90000001__NewLabel__Petal.zip', existing='dress', cat='2', code=90000001)
        self.check('90000003 - Willow Dress.zip', name='Willow Dress', code=90000003)
        self.check('20250102_Willow_Dress.zip', name='Willow Dress', code=0)
        self.pending('90000002-Azure_Parka_Petal.zip', '90000003-Azure_Parka_Petal.zip',
                     '90000001-Booth-90000002-Silver_Echo.zip')
        self.catalog.append(dict(self.catalog[0], id='alias-conflict', name='Another Parka'))
        self.pending('푸른_파카_페탈.zip')

    def test_localized_clothing(self):
        self.check('飛鳥用_花火の着物.zip', sub='飛鳥', tags=['기모노'])
        self.check('달빛한복__오빗.zip', sub='Orbit', tags=['한복'])
        self.check('Willow_Dress_Orbit_v1.1.unitypackage', name='Willow Dress', tags=['드레스'])
        self.check('Dawn__Petal+Orbit.zip', sub='Orbit + Petal', avs=['Orbit', 'Petal'])
        self.check('Dawn__Common.zip', sub='Common')
        self.check('Dawn__Fullpack.zip', sub='Fullpack')
        self.check('Amber.zip', ['Info.txt', 'Model/Dress_Orbit.fbx'], sub='Orbit', cat='2')

    def test_gimmicks(self):
        for candidate in ('별조각_기믹_오빗.zip', '虹の光_ギミック_Orbit.zip', 'Starlight_Gimmick_Orbit.zip'):
            self.check(candidate, cat='8', sub='Orbit', existing='')
        self.check('기믹__반딧불__페탈.zip', cat='8', sub='Petal', name='반딧불')
        self.check('Gimmick__Echo__Common.zip', cat='8', sub='Common', name='Echo')
        self.check('ギミック__月の風__Orbit.zip', cat='8', sub='Orbit', name='月の風')
        self.check('Lotus_Gesture_Orbit.zip', cat='8', sub='Orbit')
        self.check('Lotus_Gimmick_Passive.zip', cat='8', sub='Passive')

    def test_effect_parts_and_face_tracking(self):
        for part in ('Base', 'Effect'):
            self.check(f'StellarParticleSystem_{part}_2.0.1 (1).zip', cat='8', name='Stellar Particle System')
        for filename in ('LyricFT_Orbit_v1.0.3.zip', 'LyricFT_Orbit_v1.0.3_NativeFT_Beta02.zip'):
            self.check(filename, cat='8', name='Lyric FT', sub='Orbit')
            self.assertIn('페이셜', classify(filename, [], self.catalog, AVATARS)['tags'])

    def test_existing_gimmicks(self):
        self.check('Orbit_FTsetting_v1.1.zip', existing='face', cat='8', sub='Orbit')
        self.check('FTsetting_Petal.zip', existing='face', cat='8', sub='Petal')
        self.check('SilverEcho_v1.3.zip', existing='effect', cat='8', code=90000002)
        self.check('MoonSpark_Gimmick_Petal_v1.3.zip', existing='effect', cat='8', sub='Petal')
        self.check('Cloudy.zip', ['Assets/Orbit_FTsetting.unitypackage'], existing='face', cat='8')
        conflict = classify('Cloudy_Orbit.zip', ['Petal_FTsetting.unitypackage'], self.catalog, AVATARS)
        self.assertIn('reason', conflict)

    def test_addons(self):
        for filename in ('AZP_Petal_Plus_Gimmick_V1.1.0.zip', 'Azure_Parka_Petal_Gimmick.zip'):
            self.check(filename, cat='2', existing='dress', sub='Petal', addon=True)
        self.pending('Unlinked_Dress_Gimmick.zip', 'UnknownLabel_Plus_Gimmick.zip')

    def test_pending(self):
        self.pending('Gimmick.zip', '기믹.zip', 'ギミック.zip', 'Gimmick_Flint.zip', 'Pose.zip', 'Orbit.zip',
                     'Blue Comet Hair.zip', 'Moon_Hair_Gimmick.zip', 'Pearl_Tool_Orbit.zip', 'Dawn__Unlisted.zip', 'Willow_Dress__Unlisted.zip',
                     '기믹__별빛__Unlisted.zip', 'Unknown__Orbit.zip', 'NUL__Orbit.zip', 'data.zip', 'Test.exe',
                     'Moon_Dress.exe', 'Dress.zip', 'MaterialPack.zip', 'A/Willow_Dress.zip', 'Dawn__Common_Fullpack.zip')


class CoverTests(unittest.TestCase):
    """Mock both HTTP responses. These tests never make a network request."""
    def test_invalid_code_never_requests(self):
        with patch('public_cover._get') as get:
            for invalid in (None, True, 0, -3, '123', 1_000_000_000):
                self.assertIsNone(public_cover(invalid))
            get.assert_not_called()

    def test_rejects_nonpublic_or_mismatched_sources(self):
        item = {'id': 90000001, 'name': 'Moon Dress', 'shop': {'name': 'Sample Studio'},
                'category': {'id': 209}, 'is_adult': False,
                'images': [{'resized': 'https://booth.pximg.net/c/72x72_a2_g5/demo/i/90000001/cover.png'}]}
        for change in ({'is_adult': True}, {'is_adult': None}, {'is_placeholder': True}, {'id': 90000002},
                       {'category': {'id': 0}}, {'images': [{'resized': 'https://example.invalid/cover.png'}]}):
            with self.subTest(change=change), patch('public_cover._get') as get:
                get.return_value = 'application/json', json.dumps({**item, **change}).encode()
                self.assertIsNone(public_cover(90000001))
                self.assertEqual(get.call_count, 1)


if __name__ == '__main__':
    unittest.main()
