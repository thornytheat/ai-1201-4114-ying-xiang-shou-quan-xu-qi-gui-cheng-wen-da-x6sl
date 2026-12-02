from dataclasses import dataclass

from ..contracts import Rejected, identifier, integer, object_value

CONFIRMED = 'answer-confirmed'
CORRECTED = 'answer-corrected'
VOIDED = 'answer-voided'


@dataclass(frozen=True)
class RenewalReviewOrder:
    review_id: str
    request_id: str
    license_as_of: int

    @classmethod
    def from_body(cls, license_request_body):
        data = object_value(license_request_body, 'review')
        unknown = data.keys() - {'review_id', 'request_id', 'at'}
        if unknown:
            raise Rejected('unknown-fields', 'unsupported review fields: ' + ', '.join(sorted(unknown)))
        return cls(identifier(data.get('review_id'), 'review_id'), identifier(data.get('request_id'), 'request_id'),
                   integer(data.get('at'), 'at'))
